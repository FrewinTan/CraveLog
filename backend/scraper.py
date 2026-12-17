"""One bounded public-page request. No authentication, private API or challenge bypass."""
import asyncio
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit
import httpx
from bs4 import BeautifulSoup

MAX_RESPONSE = 2 * 1024 * 1024

class RetrievalError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)

def canonicalize_url(value: str) -> str:
    try:
        url = urlsplit(value.strip())
        if url.scheme != 'https' or url.netloc not in ('instagram.com', 'www.instagram.com'):
            raise ValueError()
        match = re.fullmatch(r'/(p|reel)/([A-Za-z0-9_-]+)/?', url.path)
        if not match:
            raise ValueError()
        return f'https://www.instagram.com/{match[1]}/{match[2]}/'
    except ValueError:
        raise RetrievalError('invalid_url', 'Use an https://www.instagram.com/p/… post or Reel link.')

@dataclass
class CaptionResult:
    caption: str
    raw_html: str
    method: str

def _caption_in_json(value, shortcode, bound=False):
    if isinstance(value, dict):
        identity = value.get('shortcode') or value.get('code')
        if isinstance(identity, str):
            if identity != shortcode:
                return None
            bound = True
        if bound:
            for key in ('articleBody', 'caption'):
                text = value.get(key)
                if isinstance(text, dict):
                    text = text.get('text')
                if isinstance(text, str) and text.strip():
                    return text.strip()
            edges = value.get('edge_media_to_caption', {}).get('edges', []) if isinstance(value.get('edge_media_to_caption'), dict) else []
            if isinstance(edges, list):
                for edge in edges:
                    text = edge.get('node', {}).get('text') if isinstance(edge, dict) and isinstance(edge.get('node'), dict) else None
                    if isinstance(text, str) and text.strip():
                        return text.strip()
        for child in value.values():
            result = _caption_in_json(child, shortcode, bound)
            if result:
                return result
    elif isinstance(value, list):
        for child in value:
            result = _caption_in_json(child, shortcode, bound)
            if result:
                return result
    return None

def parse_caption(html: str, source_url: str) -> CaptionResult:
    soup = BeautifulSoup(html, 'html.parser')
    # A returned canonical for a different post means the source cannot be trusted.
    canonical = soup.find('link', rel='canonical')
    if canonical and canonical.get('href'):
        try:
            if canonicalize_url(canonical['href']).rstrip('/').split('/')[-1] != source_url.rstrip('/').split('/')[-1]:
                raise RetrievalError('source_mismatch', 'Instagram returned a different page. Caption retrieval was stopped.')
        except RetrievalError:
            raise RetrievalError('source_mismatch', 'Instagram returned a login or unrelated page. Try another public post.')
    for script in soup.find_all('script', type=['application/ld+json', 'application/json']):
        try:
            caption = _caption_in_json(json.loads(script.string or script.get_text()), source_url.rstrip('/').split('/')[-1])
        except (ValueError, RecursionError):
            continue
        if caption:
            if len(caption) > 20000:
                raise RetrievalError('caption_too_large', 'The caption exceeds the supported length.')
            return CaptionResult(caption, html, 'public_page_json')
    # The public page may expose only its caption metadata. Preserve that provenance:
    # this can be an excerpt, never claim the full caption was retrieved.
    meta = soup.find('meta', property='og:description')
    if canonical and meta:
        match = re.search(r'\bon [^:]+: "(.*)"\.\s*$', meta.get('content', ''), re.S)
        if match and match[1].strip():
            caption = match[1].strip()
            if len(caption) <= 20000:
                return CaptionResult(caption, html, 'public_caption_metadata')
    raise RetrievalError('caption_unavailable', 'Instagram did not expose a readable caption. The post may require login, be private, or be unavailable. Try another public post or retry later.')

async def retrieve_caption(value: str) -> CaptionResult:
    source = canonicalize_url(value)
    # Fixed allowlisted host plus DNS validation; never follow redirects to login or other hosts.
    try:
        addresses = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo('www.instagram.com', 443, type=socket.SOCK_STREAM), timeout=5)
    except (OSError, TimeoutError):
        raise RetrievalError('network_error', 'Could not reach Instagram. Check your connection and retry.')
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise RetrievalError('unsafe_destination', 'Instagram resolved to an unsafe network destination.')
    try:
        async with asyncio.timeout(18):
            async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=5), follow_redirects=False, trust_env=False) as client:
                async with client.stream('GET', source, headers={'User-Agent': 'CraveLog/0.1 (caption-first personal food notebook)', 'Accept': 'text/html'}) as response:
                    if response.status_code == 429:
                        raise RetrievalError('rate_limited', 'Instagram is rate limiting requests. Wait a few minutes before retrying.')
                    if response.status_code != 200:
                        raise RetrievalError('post_unavailable', 'Instagram did not allow this post to be read. Check that it is public and retry later.')
                    if 'text/html' not in response.headers.get('content-type', ''):
                        raise RetrievalError('unexpected_response', 'Instagram returned an unexpected response instead of a post.')
                    chunks, size = [], 0
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_RESPONSE:
                            raise RetrievalError('response_too_large', 'The Instagram response exceeded the supported size.')
                        chunks.append(chunk)
                    return parse_caption(b''.join(chunks).decode('utf-8', errors='replace'), source)
    except (httpx.HTTPError, TimeoutError):
        raise RetrievalError('network_error', 'Instagram could not be reached in time. Please retry.')
