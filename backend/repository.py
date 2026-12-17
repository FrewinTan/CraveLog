"""Supabase Postgres storage, called with the authenticated user's JWT."""

from uuid import UUID


class Repository:
    def __init__(self, supabase, access_token):
        self.supabase = supabase
        self.access_token = access_token

    def rpc(self, name, **body):
        return self.supabase.request("POST", f"/rest/v1/rpc/cravelog_{name}", token=self.access_token, body=body)

    def get(self, submission_id):
        try:
            UUID(submission_id)
        except ValueError:
            return None
        return self.rpc("get", p_id=submission_id)

    def list_submissions(self):
        return self.rpc("submissions")

    def begin(self, url, retry=False, retry_of=None):
        body = {"p_url": url, "p_retry": retry}
        if retry_of is not None:
            body["p_retry_of"] = str(retry_of)
        result = self.rpc("begin", **body)
        return result["submission"], result["should_fetch"]

    def confirm(self, sid, candidates):
        try:
            UUID(sid)
        except ValueError:
            raise LookupError("Post not found.") from None
        return self.rpc("confirm", p_id=sid, p_candidates=[c.model_dump(mode="json") for c in candidates])

    def foods(self):
        return self.rpc("foods")

    def edit_food(self, food_id, candidate):
        try:
            UUID(food_id)
        except ValueError:
            raise LookupError("Food not found.") from None
        return self.rpc("edit_food", p_id=food_id, p_candidate=candidate.model_dump(mode="json"))

    def favorite_food(self, food_id, favorite):
        try:
            UUID(food_id)
        except ValueError:
            raise LookupError("Food not found.") from None
        return self.rpc("favorite_food", p_id=food_id, p_favorite=favorite)
