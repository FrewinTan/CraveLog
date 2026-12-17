import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowUpRight, Bookmark, FileText, Plus, X } from 'lucide-react';
import { api } from './lib/api';
import FilterSelect from './FilterSelect';
import type { Candidate, Submission } from './lib/api';

export default function Review({
  submission,
  onSaved,
  onError,
  confirmGuestReview,
  saveReview,
  onCancel,
}: {
  saveReview?: (candidates: Candidate[]) => Promise<void>;
  onCancel?: () => void;
  confirmGuestReview?: (candidates: Candidate[]) => Submission;
  submission: Submission;
  onSaved?: (s: Submission) => void;
  onError: (s: string) => void;
}) {
  const [candidates, setCandidates] = useState<Candidate[]>(() =>
    structuredClone(submission.candidates)
  );
  const [saving, setSaving] = useState(false);
  const reviewContainer = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!saveReview) return;
    reviewContainer.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    reviewContainer.current?.querySelector<HTMLInputElement>('input')?.focus({ preventScroll: true });
  }, []);
  const update = (id: string, field: string, value: unknown) =>
    setCandidates((cs) =>
      cs.map((c) => (c.id === id ? { ...c, [field]: value } : c))
    );
  async function confirm(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    onError('');
    try {
      if (saveReview) {
        await saveReview(candidates);
      } else {
        onSaved?.(
          confirmGuestReview
            ? confirmGuestReview(candidates)
            : await api<Submission>(`/submissions/${submission.id}/confirm`, { candidates })
        );
      }
    } catch (err) {
      onError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <section ref={reviewContainer} className={`review-card${saveReview ? ' saved-food-editor' : ''}`} aria-label={saveReview ? 'Edit saved food' : 'Review food'}>
      <div className='review-heading'>
        <span className='eyebrow'>{saveReview ? 'MY FOOD · EDIT DETAILS' : 'STEP 02 · REVIEW YOUR FOOD'}</span>
        <h2>{saveReview ? 'Edit your food find.' : 'Keep the details that matter.'}</h2>
        <p>
          {saveReview ? 'Update your saved details, then save your changes.' : 'These are rule-based suggestions from the caption. Fill in missing details, correct suggestions, and remove options you don’t want.'}
        </p>
      </div>
      <div className='review-grid'>
        <aside className='caption-source'>
          <span className='tip-label'>
            <FileText size={15} /> ORIGINAL CAPTION
          </span>
          <p>{submission.caption}</p>
          {submission.retrieval_method === 'public_caption_metadata' && (
            <small>
              Retrieved from public caption metadata. This may be an excerpt;
              check the source post for missing context.
            </small>
          )}
          <a href={submission.source_url} target='_blank' rel='noreferrer'>
            Open Instagram <ArrowUpRight size={14} />
          </a>
        </aside>
        <form onSubmit={confirm} className='review-form'>
          {candidates.map((c, i) => (
            <fieldset key={c.id} disabled={saving}>
              <div className='candidate-title'>
                <h3>Food option {i + 1}</h3>
              </div>
              {(['restaurant', 'location', 'cuisine'] as const).map((field) => (
                <div className='review-field' key={field}>
                  <label htmlFor={`${c.id}-${field}`}>
                    {field === 'restaurant'
                      ? 'Restaurant / café *'
                      : field === 'location'
                        ? 'Location / address'
                        : 'Cuisine'}
                  </label>
                  <input
                    id={`${c.id}-${field}`}
                    value={c[field] ?? ''}
                    required={field === 'restaurant'}
                    maxLength={500}
                    placeholder={
                      field === 'restaurant'
                        ? 'Enter the restaurant name'
                        : 'Unknown — add if you know'
                    }
                    onChange={(e) =>
                      update(c.id, field, e.target.value || null)
                    }
                  />
                  {c.evidence[field] && (
                    <small>Caption evidence: “{c.evidence[field]}”</small>
                  )}
                </div>
              ))}
              <div className='label-row'>
                <label>Dishes & item prices</label>
                <button
                  type='button'
                  className='text-button'
                  onClick={() =>
                    update(c.id, 'dishes', [
                      ...c.dishes,
                      { name: '', price: null, currency: null, evidence: '' },
                    ])
                  }
                  disabled={c.dishes.length >= 50}
                >
                  <Plus size={13} /> Add dish
                </button>
              </div>
              {c.dishes.length === 0 && (
                <p className='field-hint'>
                  No explicit item prices found. Add a dish if you’d like.
                </p>
              )}
              {c.dishes.map((dish, di) => (
                <div className='dish-edit' key={di}>
                  <div className='dish-inputs'>
                    <input
                      aria-label={`Dish ${di + 1} name`}
                      required
                      value={dish.name}
                      maxLength={300}
                      placeholder='Dish name'
                      onChange={(e) =>
                        update(
                          c.id,
                          'dishes',
                          c.dishes.map((d, n) =>
                            n === di ? { ...d, name: e.target.value } : d
                          )
                        )
                      }
                    />
                    <input
                      aria-label={`Dish ${di + 1} price`}
                      type='number'
                      min='0'
                      max='1000000'
                      step='0.01'
                      placeholder='Price'
                      value={dish.price ?? ''}
                      onChange={(e) =>
                        update(
                          c.id,
                          'dishes',
                          c.dishes.map((d, n) =>
                            n === di
                              ? { ...d, price: e.target.value || null }
                              : d
                          )
                        )
                      }
                    />
                    <div className={`dish-currency${!dish.currency ? ' currency-placeholder' : ''}`}>
                      <FilterSelect
                        label='Currency'
                        ariaLabel={`Dish ${di + 1} currency`}
                        value={dish.currency ?? ''}
                        options={[
                          { value: '', label: 'Unknown' },
                          ...['SGD', 'USD', 'MYR', 'EUR', 'GBP', 'AUD', 'JPY'].map((value) => ({ value, label: value })),
                        ]}
                        onChange={(value) => update(
                          c.id,
                          'dishes',
                          c.dishes.map((d, n) => n === di ? { ...d, currency: value || null } : d)
                        )}
                      />
                    </div>
                    <button
                      type='button'
                      className='text-button'
                      aria-label={`Remove dish ${di + 1}`}
                      onClick={() =>
                        update(
                          c.id,
                          'dishes',
                          c.dishes.filter((_, n) => n !== di)
                        )
                      }
                    >
                      <X size={15} />
                    </button>
                  </div>
                  {dish.evidence && (
                    <small>Caption evidence: “{dish.evidence}”</small>
                  )}
                </div>
              ))}
            </fieldset>
          ))}
          {candidates.length === 0 && (
            <div className='message error'>
              No food options selected. Reopen the submission to start the
              review again.
            </div>
          )}
          <button
            className='primary-button'
            disabled={saving || candidates.length === 0}
          >
            {saving ? 'Saving…' : saveReview ? 'Save changes' : 'Save to My Food'}
            <Bookmark size={16} />
          </button>
          {onCancel && <button type='button' className='secondary-button' disabled={saving} onClick={onCancel}>Cancel</button>}
        </form>
      </div>
    </section>
  );
}

