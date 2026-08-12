import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { PaymentReceipt } from '@/types';
import { XCircle, Clock, Loader2 } from 'lucide-react';
import { format } from 'date-fns';

const STATUS_COPY: Record<string, { title: string; description: string }> = {
  payment_failed: {
    title: 'Payment Failed',
    description: "Your payment couldn't be completed. No charge was made.",
  },
  abandoned: {
    title: 'Payment Not Completed',
    description: 'The checkout was closed before payment was completed.',
  },
  expired: {
    title: 'Payment Link Expired',
    description: 'This payment link is no longer valid. Please request a new one.',
  },
};

const DEFAULT_COPY = {
  title: 'Payment Still Processing',
  description: "We haven't received confirmation yet — this can take a moment. Refresh to check again.",
};

export const PaymentFailed: React.FC = () => {
  const [searchParams] = useSearchParams();
  const paymentId = searchParams.get('payment_id');
  const [receipt, setReceipt] = useState<PaymentReceipt | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchReceipt = () => {
    if (!paymentId) {
      setError('Missing payment reference.');
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    axiosInstance
      .get(`/api/v1/engine-room/payments/${paymentId}/receipt`)
      .then((response) => setReceipt(response.data))
      .catch((err) => {
        console.error('Failed to load payment receipt:', err);
        setError('Could not load this payment.');
      })
      .finally(() => setIsLoading(false));
  };

  useEffect(fetchReceipt, [paymentId]);

  const copy = receipt ? STATUS_COPY[receipt.status] || DEFAULT_COPY : DEFAULT_COPY;
  const isStillPending = receipt && !STATUS_COPY[receipt.status];

  return (
    <div className="min-h-screen bg-[#211a3e] flex items-center justify-center px-4 py-12 relative overflow-hidden">
      <div className="pointer-events-none absolute -top-40 -left-32 w-[32rem] h-[32rem] bg-rose-600/20 rounded-full blur-3xl" />
      <div className="pointer-events-none absolute -bottom-40 -right-32 w-[32rem] h-[32rem] bg-primary-400/20 rounded-full blur-3xl" />

      <div className="max-w-md w-full relative">
        <div className="bg-white rounded-2xl shadow-elevated p-8 border border-white/10">
          {isLoading ? (
            <div className="py-12 flex justify-center">
              <Loader2 className="w-8 h-8 text-primary-600 animate-spin" />
            </div>
          ) : error || !receipt ? (
            <div className="text-center py-6">
              <p className="text-slate-600">{error || 'Payment not found.'}</p>
            </div>
          ) : (
            <>
              <div className="text-center mb-8">
                <div
                  className={`inline-flex items-center justify-center w-16 h-16 rounded-2xl mb-4 ${
                    isStillPending ? 'bg-amber-50' : 'bg-rose-50'
                  }`}
                >
                  {isStillPending ? (
                    <Clock className="w-9 h-9 text-amber-500" />
                  ) : (
                    <XCircle className="w-9 h-9 text-rose-500" />
                  )}
                </div>
                <h1 className="text-2xl font-bold text-slate-900 mb-1 tracking-tight">{copy.title}</h1>
                <p className="text-slate-500 text-sm">{copy.description}</p>
              </div>

              <div className="rounded-xl border border-slate-200 divide-y divide-slate-100 text-sm">
                <Row label="Amount" value={`${receipt.total_amount.toFixed(2)} ${receipt.currency}`} />
                <Row label="Provider" value={receipt.provider} capitalize />
                <Row label="Status" value={receipt.status.replace(/_/g, ' ')} capitalize />
                {receipt.failure_reason && <Row label="Reason" value={receipt.failure_reason} />}
                {receipt.order_id && <Row label="Order ID" value={receipt.order_id} mono />}
                <Row label="Payment ID" value={receipt.payment_id} mono />
                {receipt.payment_failed_at && (
                  <Row
                    label="Failed at"
                    value={format(new Date(receipt.payment_failed_at), 'MMM dd, yyyy HH:mm')}
                  />
                )}
              </div>

              <button
                onClick={fetchReceipt}
                className="w-full mt-6 px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all text-sm"
              >
                Check again
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

const Row: React.FC<{ label: string; value: string; mono?: boolean; capitalize?: boolean }> = ({
  label,
  value,
  mono,
  capitalize,
}) => (
  <div className="flex items-center justify-between px-4 py-3">
    <span className="text-slate-500">{label}</span>
    <span className={[mono ? 'font-mono text-xs' : 'text-slate-700', capitalize ? 'capitalize' : ''].join(' ')}>
      {value}
    </span>
  </div>
);
