import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { Payment } from '@/types';
import { CreditCard, Link as LinkIcon, CheckCircle, XCircle, Clock, Copy } from 'lucide-react';
import { format } from 'date-fns';
import toast from 'react-hot-toast';

export const Payments: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [payments, setPayments] = useState<Payment[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [statusFilter, setStatusFilter] = useState<string>('all');

  const [form, setForm] = useState({
    client_name: '',
    client_email: '',
    client_phone: '',
    amount: '',
    currency: 'AED',
    description: '',
  });

  useEffect(() => {
    fetchPayments();
  }, [botId]);

  const fetchPayments = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/payments/list', { params: { bot_id: botId } });
      setPayments(response.data);
    } catch (error) {
      console.error('Failed to fetch payments:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleCreatePayment = async () => {
    try {
      await axiosInstance.post('/api/v1/engine-room/payments/create-link', {
        ...form,
        amount: parseFloat(form.amount),
      }, { params: { bot_id: botId } });
      toast.success('Payment link created!');
      setShowCreateForm(false);
      setForm({
        client_name: '',
        client_email: '',
        client_phone: '',
        amount: '',
        currency: 'AED',
        description: '',
      });
      fetchPayments();
    } catch (error) {
      console.error('Failed to create payment:', error);
    }
  };

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text);
    toast.success('Copied to clipboard!');
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'payment_succeeded':
        return 'bg-emerald-50 text-emerald-700';
      case 'payment_failed':
        return 'bg-red-50 text-red-700';
      case 'payment_pending':
      case 'link_generated':
        return 'bg-amber-50 text-amber-700';
      default:
        return 'bg-slate-100 text-slate-600';
    }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case 'payment_succeeded':
        return <CheckCircle className="w-4 h-4" />;
      case 'payment_failed':
        return <XCircle className="w-4 h-4" />;
      default:
        return <Clock className="w-4 h-4" />;
    }
  };

  const filteredPayments = statusFilter === 'all'
    ? payments
    : payments.filter((p) => p.status === statusFilter);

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
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Payments</h1>
          <p className="mt-1 text-sm text-slate-500">Manage payment links and track transactions</p>
        </div>
        <div className="flex space-x-3">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-4 py-2.5 bg-white border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition shadow-soft"
          >
            <option value="all">All Status</option>
            <option value="pending">Pending</option>
            <option value="link_generated">Link Generated</option>
            <option value="payment_pending">Payment Pending</option>
            <option value="payment_succeeded">Succeeded</option>
            <option value="payment_failed">Failed</option>
          </select>
          <button
            onClick={() => setShowCreateForm(!showCreateForm)}
            className="flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all"
          >
            <LinkIcon className="w-4 h-4 mr-2" />
            Create Payment Link
          </button>
        </div>
      </div>

      {/* Stats Cards */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Total Succeeded</p>
              <p className="text-2xl font-bold text-emerald-600 mt-1">
                AED {payments.filter((p) => p.status === 'payment_succeeded')
                  .reduce((sum, p) => sum + p.total_amount, 0).toLocaleString()}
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
              <p className="text-sm text-slate-500">Pending</p>
              <p className="text-2xl font-bold text-amber-600 mt-1">
                {payments.filter((p) => p.status === 'payment_pending' || p.status === 'link_generated').length}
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
              <p className="text-sm text-slate-500">Failed</p>
              <p className="text-2xl font-bold text-red-600 mt-1">
                {payments.filter((p) => p.status === 'payment_failed').length}
              </p>
            </div>
            <div className="bg-red-50 rounded-xl p-3">
              <XCircle className="w-6 h-6 text-red-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Success Rate</p>
              <p className="text-2xl font-bold text-primary-600 mt-1">
                {payments.length > 0
                  ? ((payments.filter((p) => p.status === 'payment_succeeded').length / payments.length) * 100).toFixed(1)
                  : 0}%
              </p>
            </div>
            <div className="bg-primary-50 rounded-xl p-3">
              <CreditCard className="w-6 h-6 text-primary-600" />
            </div>
          </div>
        </div>
      </div>

      {/* Create Payment Form */}
      {showCreateForm && (
        <div className="bg-white rounded-2xl shadow-card border border-slate-200/70 p-6 animate-fadeIn">
          <h3 className="text-base font-semibold text-slate-900 mb-4">Create Payment Link</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">Client Name</label>
              <input
                type="text"
                value={form.client_name}
                onChange={(e) => setForm({ ...form, client_name: e.target.value })}
                className="w-full px-3 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                placeholder="John Doe"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">Client Email</label>
              <input
                type="email"
                value={form.client_email}
                onChange={(e) => setForm({ ...form, client_email: e.target.value })}
                className="w-full px-3 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                placeholder="john@example.com"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">Client Phone</label>
              <input
                type="tel"
                value={form.client_phone}
                onChange={(e) => setForm({ ...form, client_phone: e.target.value })}
                className="w-full px-3 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                placeholder="+971501234567"
              />
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-2">Amount</label>
              <input
                type="number"
                value={form.amount}
                onChange={(e) => setForm({ ...form, amount: e.target.value })}
                className="w-full px-3 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                placeholder="10000"
              />
            </div>
            <div className="md:col-span-2">
              <label className="block text-sm font-medium text-slate-700 mb-2">Description</label>
              <input
                type="text"
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                className="w-full px-3 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                placeholder="DBA Thesis Payment"
              />
            </div>
          </div>
          <button
            onClick={handleCreatePayment}
            className="mt-4 w-full bg-gradient-brand text-white py-2.5 rounded-xl shadow-soft hover:brightness-110 transition-all font-medium"
          >
            Generate Payment Link
          </button>
        </div>
      )}

      {/* Payments Table */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-100">
            <thead className="bg-slate-50/80">
              <tr>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Client
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Amount
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Total (Inc. VAT)
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Provider
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Status
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Created
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody className="bg-white divide-y divide-slate-100">
              {filteredPayments.map((payment) => (
                <tr key={payment.id} className="hover:bg-slate-50/70 transition-colors">
                  <td className="px-6 py-4 whitespace-nowrap">
                    <div className="text-sm font-medium text-slate-900">{payment.client_name}</div>
                    <div className="text-sm text-slate-500">{payment.client_email}</div>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-900">
                    {payment.currency} {payment.amount.toLocaleString()}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm font-semibold text-slate-900">
                    {payment.currency} {payment.total_amount.toLocaleString()}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500 capitalize">
                    {payment.payment_provider}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap">
                    <span className={`flex items-center w-fit space-x-1 px-2.5 py-1 text-xs font-semibold rounded-full ${getStatusColor(payment.status)}`}>
                      {getStatusIcon(payment.status)}
                      <span>{payment.status.replace('_', ' ')}</span>
                    </span>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                    {format(new Date(payment.created_at), 'MMM dd, yyyy')}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm">
                    {payment.payment_link && (
                      <button
                        onClick={() => copyToClipboard(payment.payment_link!)}
                        className="flex items-center text-primary-600 hover:text-primary-700 font-medium"
                      >
                        <Copy className="w-4 h-4 mr-1" />
                        Copy Link
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {filteredPayments.length === 0 && (
          <div className="text-center py-12">
            <CreditCard className="w-12 h-12 text-slate-300 mx-auto mb-4" />
            <p className="text-slate-500">No payments found</p>
          </div>
        )}
      </div>
    </div>
  );
};
