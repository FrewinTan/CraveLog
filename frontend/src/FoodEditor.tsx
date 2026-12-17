import Review from './Review';
import { api } from './lib/api';
import type { Candidate, Food, Submission } from './lib/api';

export default function FoodEditor({ food, signedIn, onSaved, onError, onCancel }: {
  food: Food; signedIn: boolean; onSaved: (food: Food) => void;
  onError: (message: string) => void; onCancel: () => void;
}) {
  const candidate: Candidate = {
    id: food.candidate_id, restaurant: food.restaurant, location: food.location,
    cuisine: food.cuisine, dishes: food.dishes, evidence: food.evidence,
  };
  const submission: Submission = {
    id: food.submission_id, source_url: food.source_url, status: 'saved', caption: null,
    candidates: [candidate], error: null, created_at: food.saved_at, retrieval_method: null,
  };
  return <Review submission={submission} onError={onError} onCancel={onCancel}
    saveReview={async ([edited]) => {
      const updated = signedIn
        ? await api<Food>(`/foods/${food.id}/edit`, { candidate: edited })
        : { ...food, ...edited, id: food.id };
      onSaved(updated);
    }} />;
}
