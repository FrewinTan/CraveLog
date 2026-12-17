export function canonicalizePostUrl(value: string): string {
  let url: URL;
  try {
    url = new URL(value.trim());
  } catch {
    throw new Error(
      'Enter a full Instagram post or Reel link, starting with https://.'
    );
  }
  if (
    url.protocol !== 'https:' ||
    !['instagram.com', 'www.instagram.com'].includes(url.hostname) ||
    url.port ||
    url.username ||
    url.password
  )
    throw new Error('Use an https://www.instagram.com/p/… or /reel/… link.');
  const match = /^\/(p|reel)\/([A-Za-z0-9_-]+)\/?$/.exec(url.pathname);
  if (!match)
    throw new Error(
      'Copy a link to an Instagram post or Reel. Profile and story links are not supported.'
    );
  return `https://www.instagram.com/${match[1]}/${match[2]}/`;
}
