import { useEffect, useRef, useState } from 'react';
import {
  Bookmark,
  ChefHat,
  RefreshCw,
  Utensils,
} from 'lucide-react';
import { api } from './lib/api';
import { PendingRequests } from './lib/pendingRequests';

type Ranking = { name: string; count: number };
type Insights = {
  summary: { saved_foods: number; dishes: number; cuisines: Ranking[] };
};

export default function FoodInsights() {
  const [stats, setStats] = useState<Insights | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const requests = useRef(new PendingRequests());

  useEffect(() => {
    let active = true;
    setBusy(true);
    setError('');
    requests.current
      .read('/analytics', () => api<Insights>('/analytics'))
      .then((data) => {
        if (active) setStats(data);
      })
      .catch((err: Error) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setBusy(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const topCuisine = stats?.summary?.cuisines?.[0];

  return (
    <section className='food-insights' aria-label='Your notebook insights'>
      <div className='food-insights-body' aria-busy={busy}>
        {error && (
          <div className='message error' role='alert'>
            {error}
          </div>
        )}

        {busy && !stats && (
          <div className='insights-loading'>
            <RefreshCw size={20} className='spin' aria-hidden='true' />
            <p>Loading your insights…</p>
          </div>
        )}

        {stats && (
          <div className='insights-kpi-grid'>
            <article className='insights-kpi-card'>
              <div className='insights-kpi-icon'>
                <Bookmark size={18} aria-hidden='true' />
              </div>
              <div className='insights-kpi-content'>
                <span className='insights-kpi-label'>Number of food finds</span>
                <strong className='insights-kpi-value'>{stats.summary.saved_foods}</strong>
                <span className='insights-kpi-sub'>Saved places in your notebook</span>
              </div>
            </article>

            <article className='insights-kpi-card'>
              <div className='insights-kpi-icon'>
                <Utensils size={18} aria-hidden='true' />
              </div>
              <div className='insights-kpi-content'>
                <span className='insights-kpi-label'>Dishes logged</span>
                <strong className='insights-kpi-value'>{stats.summary.dishes}</strong>
                <span className='insights-kpi-sub'>Total dishes recorded across all finds</span>
              </div>
            </article>

            <article className='insights-kpi-card'>
              <div className='insights-kpi-icon'>
                <ChefHat size={18} aria-hidden='true' />
              </div>
              <div className='insights-kpi-content'>
                <span className='insights-kpi-label'>Top cuisine</span>
                <strong className='insights-kpi-value is-text'>{topCuisine?.name ?? '—'}</strong>
                <span className='insights-kpi-sub'>
                  {topCuisine
                    ? `${topCuisine.count} ${topCuisine.count === 1 ? 'find' : 'finds'} in your notebook`
                    : 'No cuisines yet'}
                </span>
              </div>
            </article>
          </div>
        )}
      </div>
    </section>
  );
}
