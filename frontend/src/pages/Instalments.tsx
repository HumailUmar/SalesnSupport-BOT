import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { InstalmentPlan, Instalment } from '@/types';
import { Calendar, CheckCircle, Clock, AlertCircle, Link as LinkIcon, Copy, Loader2 } from 'lucide-react';
import { format } from 'date-fns';
import toast from 'react-hot-toast';

export const Instalments: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [plans, setPlans] = useState<InstalmentPlan[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedPlan, setSelectedPlan] = useState<string | null>(null);
  const [instalments, setInstalments] = useState<Instalment[]>([]);
  const [generatingId, setGeneratingId] = useState<string | null>(null);
  const [generatedLinks, setGeneratedLinks] = useState<Record<string, string>>({});

  useEffect(() => {
    fetchPlans();
  }, [botId]);

  useEffect(() => {
    if (selectedPlan) {
      fetchInstalments(selectedPlan);
    }
  }, [selectedPlan]);

  const fetchPlans = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/instalments/plans', { params: { bot_id: botId } });
      setPlans(response.data);
    } catch (error) {
      console.error('Failed to fetch instalment plans:', error);
    } finally {
      setLoading(false);
    }
  };

  const fetchInstalments = async (planId: string) => {
    try {
      const response = await axiosInstance.get(`/api/v1/engine-room/instalments/${planId}/schedule`);
      setInstalments(response.data.instalments || []);
    } catch (error) {
      console.error('Failed to fetch instalments:', error);
    }
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'paid':
        return 'bg-emerald-50 text-emerald-700';
      case 'overdue':
        return 'bg-red-50 text-red-700';
      case 'pending':
        return 'bg-amber-50 text-amber-700';
      default:
        return 'bg-slate-100 text-slate-600';
    }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case 'paid':
        return <CheckCircle className="w-4 h-4" />;
      case 'overdue':
        return <AlertCircle className="w-4 h-4" />;
      default:
        return <Clock className="w-4 h-4" />;
    }
  };

  /**
   * Generates a real Stripe/Meezan payment link tied to this specific
   * instalment (is_instalment/instalment_plan_id/instalment_number) — without
   * these, the backend has no way to know which schedule row to mark paid
   * once the payment succeeds, which is exactly the bug this button closes.
   */
  const handleGenerateLink = async (instalment: Instalment) => {
    const plan = plans.find((p) => p.id === instalment.plan_id);
    if (!plan) return;

    setGeneratingId(instalment.id);
    try {
      const response = await axiosInstance.post('/api/v1/engine-room/payments/create-link', {
        conversation_id: plan.conversation_id,
        client_id: plan.client_id,
        order_id: plan.order_id,
        amount: instalment.amount,
        currency: 'AED',
        description: instalment.description || `Instalment #${instalment.instalment_number} — Order ${plan.order_id}`,
        is_instalment: true,
        instalment_plan_id: plan.id,
        instalment_number: instalment.instalment_number,
      }, { params: { bot_id: botId } });
      const link = response.data?.payment_link;
      if (link) {
        setGeneratedLinks((prev) => ({ ...prev, [instalment.id]: link }));
        toast.success(`Payment link generated for instalment #${instalment.instalment_number}`);
      }
    } catch (error) {
      console.error('Failed to generate instalment payment link:', error);
      toast.error('Failed to generate payment link');
    } finally {
      setGeneratingId(null);
    }
  };

  const copyLink = (link: string) => {
    navigator.clipboard.writeText(link);
    toast.success('Copied to clipboard!');
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Instalment Plans</h1>
        <p className="mt-1 text-sm text-slate-500">Manage payment instalments and track schedules</p>
      </div>

      {/* Stats Cards */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Active Plans</p>
              <p className="text-2xl font-bold text-blue-600 mt-1">
                {plans.filter((p) => p.status === 'active').length}
              </p>
            </div>
            <div className="bg-blue-50 rounded-xl p-3">
              <Calendar className="w-6 h-6 text-blue-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Total Collected</p>
              <p className="text-2xl font-bold text-emerald-600 mt-1">
                AED {plans.reduce((sum, p) => sum + p.amount_paid, 0).toLocaleString()}
              </p>
            </div>
            <div className="bg-emerald-50 rounded-xl p-3">
              <CheckCircle className="w-6 h-6 text-emerald-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Pending Amount</p>
              <p className="text-2xl font-bold text-amber-600 mt-1">
                AED {plans.reduce((sum, p) => sum + p.amount_pending, 0).toLocaleString()}
              </p>
            </div>
            <div className="bg-amber-50 rounded-xl p-3">
              <Clock className="w-6 h-6 text-amber-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Overdue</p>
              <p className="text-2xl font-bold text-red-600 mt-1">
                {plans.reduce((sum, p) => sum + (p.status === 'defaulted' ? 1 : 0), 0)}
              </p>
            </div>
            <div className="bg-red-50 rounded-xl p-3">
              <AlertCircle className="w-6 h-6 text-red-600" />
            </div>
          </div>
        </div>
      </div>

      {/* Plans Table */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-100">
          <h3 className="text-base font-semibold text-slate-900">Instalment Plans</h3>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-100">
            <thead className="bg-slate-50/80">
              <tr>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Order ID
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Order Type
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Plan Type
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Total Amount
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Paid / Total
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Progress
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Status
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody className="bg-white divide-y divide-slate-100">
              {plans.map((plan) => {
                const progress = (plan.instalments_paid / plan.total_instalments) * 100;
                return (
                  <tr key={plan.id} className="hover:bg-slate-50/70 transition-colors">
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                      {plan.order_id}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500 capitalize">
                      {plan.order_type.replace('_', ' ')}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500 capitalize">
                      {plan.plan_type.replace('_', ' ')}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-semibold text-slate-900">
                      AED {plan.total_amount.toLocaleString()}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {plan.instalments_paid} / {plan.total_instalments}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <div className="w-full bg-slate-100 rounded-full h-2">
                        <div
                          className="bg-gradient-brand h-2 rounded-full transition-all"
                          style={{ width: `${progress}%` }}
                        />
                      </div>
                      <p className="text-xs text-slate-500 mt-1">{progress.toFixed(0)}%</p>
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <span
                        className={`px-2.5 py-1 text-xs font-semibold rounded-full ${getStatusColor(plan.status)}`}
                      >
                        {plan.status}
                      </span>
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm">
                      <button
                        onClick={() => setSelectedPlan(selectedPlan === plan.id ? null : plan.id)}
                        className="text-primary-600 hover:text-primary-700 font-medium"
                      >
                        {selectedPlan === plan.id ? 'Hide' : 'View'} Details
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {plans.length === 0 && (
          <div className="text-center py-12">
            <Calendar className="w-12 h-12 text-slate-300 mx-auto mb-4" />
            <p className="text-slate-500">No instalment plans found</p>
          </div>
        )}
      </div>

      {/* Instalment Details */}
      {selectedPlan && instalments.length > 0 && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden animate-fadeIn">
          <div className="px-6 py-4 border-b border-slate-100">
            <h3 className="text-base font-semibold text-slate-900">Instalment Schedule</h3>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100">
              <thead className="bg-slate-50/80">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    #
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Description
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Amount
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Due Date
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Paid Date
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Status
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Payment Link
                  </th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-slate-100">
                {instalments.map((instalment) => (
                  <tr key={instalment.id} className="hover:bg-slate-50/70 transition-colors">
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                      {instalment.instalment_number}
                    </td>
                    <td className="px-6 py-4 text-sm text-slate-500">{instalment.description}</td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-semibold text-slate-900">
                      AED {instalment.amount.toLocaleString()}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {format(new Date(instalment.due_date), 'MMM dd, yyyy')}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {instalment.paid_date
                        ? format(new Date(instalment.paid_date), 'MMM dd, yyyy')
                        : '-'}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <span className={`flex items-center w-fit space-x-1 px-2.5 py-1 text-xs font-semibold rounded-full ${getStatusColor(instalment.status)}`}>
                        {getStatusIcon(instalment.status)}
                        <span>{instalment.status}</span>
                      </span>
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm">
                      {instalment.status === 'paid' ? (
                        <span className="text-slate-400">—</span>
                      ) : generatedLinks[instalment.id] ? (
                        <button
                          onClick={() => copyLink(generatedLinks[instalment.id])}
                          className="flex items-center gap-1.5 text-primary-600 hover:text-primary-700 font-medium"
                        >
                          <Copy className="w-3.5 h-3.5" />
                          Copy Link
                        </button>
                      ) : (
                        <button
                          onClick={() => handleGenerateLink(instalment)}
                          disabled={generatingId === instalment.id}
                          className="flex items-center gap-1.5 text-primary-600 hover:text-primary-700 font-medium disabled:opacity-50"
                        >
                          {generatingId === instalment.id ? (
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                          ) : (
                            <LinkIcon className="w-3.5 h-3.5" />
                          )}
                          Generate Link
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
