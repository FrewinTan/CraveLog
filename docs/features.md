# Feature notes

## Community forum

Open **Community** in the sidebar (or `/#/forum`). Everyone can read collections and discussions without signing in. Signed-in users can share 1–20 selected entries from My Food, post comments and threaded replies, vote up/down, and remove their own posts or comments. **My Food → Share a collection** opens the composer. Newest/Top sorting, title/body/collection search, pagination, and discussion permalinks are supported.

Run `backend/supabase/schema/forum.sql` once after the core schema to enable the forum in an existing project. This is the schema for new feature tables/functions; it does not recreate the existing food tables or import data. The code has not changed a hosted Supabase database or published any real user content.

Publishing creates a curated public snapshot of the selected reviewed finds: restaurant, location, cuisine, dishes/prices, and Instagram source. The preview shows these selected finds before publishing. Raw captions, evidence excerpts, private review history, email addresses, and the rest of the notebook are not included. Snapshots stay unchanged if the private notebook later changes. Author display names are copied from account metadata; missing names use “Food lover,” never email addresses.

`forum_posts`, `forum_comments`, and `forum_votes` have RLS enabled and no direct anonymous/authenticated table grants. Public read RPCs return whitelisted fields. Write RPCs require `auth.uid()`, select food IDs only from the caller’s notebook, and check ownership before removal. A reply must belong to the same post, with at most six comment levels. Each user has one vote per post; clicking a selected vote removes it. Comments are soft-deleted into placeholders so existing replies remain visible; removed posts disappear from public reads. Text is rendered as text, with no raw HTML rendering.

API tests cover public reads, authenticated mutations, invalid selections and CSRF. SQL tests verify snapshot privacy, account isolation, vote replacement, pagination, threaded replies and deletion. Frontend tests cover discussion links and reply ordering. CI runs forum schema and database checks alongside the existing pipeline suite.

## Edit saved foods

In My Food, choose **Edit** on a food card to update the restaurant, location, cuisine, dishes, prices or currencies, then **Save changes**. Cancel discards the form. Account edits update the existing food and append a before/after review in the same transaction; the original machine extraction and previously published forum snapshots remain unchanged. Guest edits are saved in browser storage only.

For an existing database, run `backend/supabase/schema/edit_food.sql` in Supabase SQL Editor once, then restart the backend. Fresh databases include this function in `schema.sql`. The update removes the one-review-per-submission limit so every edit can keep its own history. It preserves existing rows.

## Session verification and voting responsiveness

The API reuses Supabase-verified public user details for up to 30 seconds per access token, capped by the JWT expiry. Public forum reads avoid this extra lookup: they send the access token directly to PostgREST, which verifies the JWT before running the public RPC. A rejected token triggers normal Auth refresh, with anonymous fallback only for invalid sessions. Private writes and account routes retain their Auth checks. This bounded in-memory cache belongs to each backend process; it is populated only from successful Auth responses, uses hashed token keys and is cleared for the session on logout. A different token must be verified separately. Supabase still validates the original JWT on every Data API/RLS request. User metadata or external account-state changes may take up to 30 seconds to be reflected by the API's cached user lookup.

Forum votes update immediately in the UI. One request per post runs at a time; rapid clicks are combined into the latest choice. The buttons stay usable while saving, other posts remain independent, and a failed request restores the last confirmed vote with an error.

## Save community food and profile settings

The community's **Share a collection** button uses the same discussion icon as My Food. In a post's collection, choose **Save to My Food** on an individual find. Guests are prompted to sign in. A signed-in save copies only the public snapshot into the viewer's own `foods`, with an owned saved submission linking its Instagram source. It never reads the author's private extraction or review history, and never enqueues Kafka work. Repeat saves of the same post/find reuse the existing copy without overwriting private edits. Deleting the public post does not remove other users' saved copies.

Copied foods display **Saved from community**. Their first personal edit creates a before/after review and marks them reviewed; the immutable public snapshot remains unchanged. Saves preserve provenance in `foods.record.saved_from_forum` rather than adding a cross-account foreign key.

For an existing project, run `backend/supabase/schema/forum_save.sql` in Supabase SQL Editor, then restart the backend. This also supplies the current food-edit function; it preserves existing rows. Fresh installs already include the feature in `forum.sql`. Do not rerun the full schemas on an existing database.

Click the profile at the bottom of the sidebar to open **Settings** (`/#/settings`). You can see your permanent username, private email address and sign out. On mobile, use the settings icon in navigation. Usernames are chosen at signup and cannot be changed. Previously published content keeps its original attribution. Guests see the browser-storage explanation and a sign-in action. The API rejects username edits.

## Edit community posts

Authors can choose **Edit post** in a post's three-dot menu, in the feed or discussion, to edit its title and description in place. Save persists the changes; Cancel discards the draft. Editing preserves the published food snapshot, author attribution, creation time, votes, comments and other users' saved copies. Collection membership is fixed after publication so existing saved-food references stay valid. The authenticated API accepts only post text, and the database enforces author ownership and rejects edits to removed posts.

Existing projects: run `backend/supabase/schema/forum_edit.sql` in Supabase SQL Editor. Fresh installations include the edit function in `forum.sql`.

The Community component retains its viewer-scoped feed across workspace tab changes, reusing it for up to 30 seconds. It revalidates when stale and supports manual refresh. Opening a known post displays its public details immediately while comments load; overlapping reads of the same page are deduplicated. Feed state is discarded when the signed-in account changes. These optimizations require no database schema update.

## Favourite foods

Use the star beside Edit on a saved food to add or remove a favourite, then select **Favourites** to see starred foods. Changes appear immediately; failed saves restore the last confirmed choice. Favourites require an account and persist privately in `foods.record.favorite`. Guests can see the star; clicking it opens the sign-in/sign-up modal without changing the food. Favouriting creates no review or Kafka event, survives food edits, and is excluded from public collections and community copies.

Existing projects: run `backend/supabase/schema/favorite_food.sql` once in Supabase SQL Editor. Fresh installations include the function in `schema.sql`; do not rerun the full schema on an existing project.

## Permanent usernames

Signup explains that usernames are public and permanent. Settings displays the username read-only. Existing projects: run `backend/supabase/schema/immutable_username.sql` once in Supabase SQL Editor to prevent username changes through direct Auth requests as well. Current account names are preserved; unrelated metadata and password updates remain allowed. Fresh installations include this guard in `schema.sql`.

← [Back to README](../README.md)
