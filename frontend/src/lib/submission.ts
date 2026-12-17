export function submissionFailure(errorCode?: string | null) {
  if (errorCode === 'delivery_timeout') {
    return { title: 'Delivery isn’t confirmed yet.', retryLabel: 'Retry sending' };
  }
  if (errorCode === 'delivery_failed') {
    return { title: 'We couldn’t send your post for processing.', retryLabel: 'Retry sending' };
  }
  if (errorCode === 'processing_failed' || errorCode === 'processing_timeout') {
    return { title: 'We couldn’t process this post.', retryLabel: 'Retry processing' };
  }
  return { title: 'We couldn’t read this caption.', retryLabel: 'Retry caption retrieval' };
}

export function submissionProgress(stage?: string, saving = false) {
  if (saving) return { label: 'Saving', title: 'Saving your post…', description: 'Keeping your link so it can be processed in the background.' };
  if (stage === 'queued') return { label: 'Queued', title: 'Your post is queued.', description: 'Your link is saved and waiting to be processed. This page will update automatically.' };
  if (stage === 'sending') return { label: 'Sending', title: 'Sending your post…', description: 'We’re sending your saved link for processing. This page will update automatically.' };
  return { label: 'Processing', title: 'Processing your post…', description: 'We’re checking for food details. This page will update when they’re ready.' };
}
