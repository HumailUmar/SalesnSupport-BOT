import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { PaymentReceipt } from '@/types';
import { CheckCircle2, Loader2 } from 'lucide-react';
import { format } from 'date-fns';

export const PaymentSuccess: React.FC = () => {
  const [searchParams] = useSearchParams();
  const paymentId = searchParams.get('payment_id');
  const [receipt, setReceipt] = useState<PaymentReceipt | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!paymentId) {
      setError('Missing payment reference.');
      setIsLoading(false);
      return;
    }

    axiosInstance
      .get(`/api/v1/engine-room/payments/${paymentId}/receipt`)
      .then((response) => setReceipt(response.data))
      .catch((err) => {
        console.error('Failed to load payment receipt:', err);
        setError('Could not load this payment.');
      })
      .finally(() => setIsLoading(false));
  }, [paymentId]);

  return (
    <div className="min-h-screen bg-[#211a3e] flex items-center justify-center px-4 py-12 relative overflow-hidden">
      <div className="pointer-events-none absolute -top-40 -left-32 w-[32rem] h-[32rem] bg-emerald-600/20 rounded-full blur-3xl" />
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
                <div className="inline-flex items-center justify-center w-16 h-16 bg-emerald-50 rounded-2xl mb-4">
                  <CheckCircle2 className="w-9 h-9 text-emerald-500" />
                </div>
                <h1 className="text-2xl font-bold text-slate-900 mb-1 tracking-tight">Payment Successful</h1>
                <p className="text-slate-500 text-sm">
                  {receipt.is_instalment
                    ? `Instalment ${receipt.instalment_number ?? ''} received — thank you.`
                    : 'Thank you — your payment has been received.'}
                </p>
              </div>

              <div className="rounded-xl border border-slate-200 divide-y divide-slate-100 text-sm">
                <Row label="Amount" value={`${receipt.amount.toFixed(2)} ${receipt.currency}`} />
                <Row label="VAT" value={`${receipt.vat_amount.toFixed(2)} ${receipt.currency}`} />
                <Row label="Transaction fee" value={`${receipt.transaction_fee_amount.toFixed(2)} ${receipt.currency}`} />
                <Row
                  label="Total paid"
                  value={`${receipt.total_amount.toFixed(2)} ${receipt.currency}`}
                  emphasize
                />
                <Row label="Provider" value={receipt.provider} capitalize />
                {receipt.order_id && <Row label="Order ID" value={receipt.order_id} mono />}
                <Row label="Payment ID" value={receipt.payment_id} mono />
                {receipt.completed_at && (
                  <Row label="Completed" value={format(new Date(receipt.completed_at), 'MMM dd, yyyy HH:mm')} />
                )}
              </div>

              <p className="text-center text-xs text-slate-400 mt-6">
                You can close this page — a confirmation has been sent to your chat.
              </p>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

const Row: React.FC<{
  label: string;
  value: string;
  emphasize?: boolean;
  mono?: boolean;
  capitalize?: boolean;
}> = ({ label, value, emphasize, mono, capitalize }) => (
  <div className="flex items-center justify-between px-4 py-3">
    <span className="text-slate-500">{label}</span>
    <span
      className={[
        emphasize ? 'font-semibold text-slate-900' : 'text-slate-700',
        mono ? 'font-mono text-xs' : '',
        capitalize ? 'capitalize' : '',
      ].join(' ')}
    >
      {value}
    </span>
  </div>
);
