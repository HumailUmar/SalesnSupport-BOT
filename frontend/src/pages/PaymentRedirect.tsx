import React, { useEffect, useState } from 'react';
import { useSearchParams, useNavigate } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { Loader2 } from 'lucide-react';

const TERMINAL_SUCCESS = new Set(['payment_succeeded']);
const TERMINAL_OTHER = new Set(['payment_failed', 'abandoned', 'expired']);
const POLL_INTERVAL_MS = 2000;
const MAX_POLLS = 6; // ~12s — matches the backend's own reconciliation cadence

/**
 * Public landing page Stripe/Meezan redirect the client's browser to once
 * checkout finishes (see get_payment_redirect_url() in the backend). Looks up
 * the real payment status and forwards on to /payment-success or
 * /payment-failed — the two pages the client actually sees a transcript on.
 *
 * Polls briefly instead of deciding on the first response: the client can land
 * here before the webhook (or the 10s server-side reconciliation sweep) has
 * caught up, so an instant "not succeeded yet" read would be a false negative.
 */
export const PaymentRedirect: React.FC = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const paymentId = searchParams.get('payment_id');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!paymentId) {
      setError('Missing payment reference.');
      return;
    }

    let cancelled = false;

    const poll = async (attempt: number) => {
      try {
        const response = await axiosInstance.get(`/api/v1/engine-room/payments/${paymentId}/receipt`);
        const status: string = response.data?.status;

        if (cancelled) return;

        if (TERMINAL_SUCCESS.has(status)) {
          navigate(`/payment-success?payment_id=${paymentId}`, { replace: true });
          return;
        }
        if (TERMINAL_OTHER.has(status) || attempt >= MAX_POLLS) {
          navigate(`/payment-failed?payment_id=${paymentId}`, { replace: true });
          return;
        }

        setTimeout(() => poll(attempt + 1), POLL_INTERVAL_MS);
      } catch (err) {
        console.error('Failed to check payment status:', err);
        if (!cancelled) {
          navigate(`/payment-failed?payment_id=${paymentId}`, { replace: true });
        }
      }
    };

    poll(0);

    return () => {
      cancelled = true;
    };
  }, [paymentId, navigate]);

  return (
    <div className="min-h-screen flex items-center justify-center bg-[#f8f8fc] px-4">
      <div className="text-center">
        {error ? (
          <p className="text-slate-600">{error}</p>
        ) : (
          <>
            <Loader2 className="w-10 h-10 text-primary-600 animate-spin mx-auto mb-4" />
            <p className="text-slate-600">Confirming your payment…</p>
          </>
        )}
      </div>
    </div>
  );
};
