import React, { useState, useEffect } from 'react';
import axiosInstance from '@/lib/axios';
import { PendingAccount, ActiveAccount } from '@/types';
import { UserCheck, Check, X, ShieldAlert, UserPlus, Users } from 'lucide-react';
import { format } from 'date-fns';
import toast from 'react-hot-toast';

export const PendingRequests: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'pending' | 'active'>('pending');

  const [pendingAccounts, setPendingAccounts] = useState<PendingAccount[]>([]);
  const [activeAccounts, setActiveAccounts] = useState<ActiveAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [processingId, setProcessingId] = useState<string | null>(null);

  useEffect(() => {
    fetchAll();
  }, []);

  const fetchAll = async () => {
    try {
      const [pendingRes, activeRes] = await Promise.all([
        axiosInstance.get('/api/v1/admin/pending-accounts'),
        axiosInstance.get('/api/v1/admin/accounts'),
      ]);
      setPendingAccounts(pendingRes.data);
      setActiveAccounts(activeRes.data);
    } catch (error: any) {
      if (error.response?.status === 403) {
        setForbidden(true);
      }
      console.error('Failed to fetch accounts:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleApprove = async (account: PendingAccount) => {
    setProcessingId(account.id);
    try {
      await axiosInstance.post(`/api/v1/admin/pending-accounts/${account.id}/approve`);
      toast.success(`${account.name} approved — they can now log in`);
      setPendingAccounts((prev) => prev.filter((a) => a.id !== account.id));
    } catch (error) {
      console.error('Failed to approve account:', error);
    } finally {
      setProcessingId(null);
    }
  };

  const handleReject = async (account: PendingAccount) => {
    setProcessingId(account.id);
    try {
      await axiosInstance.post(`/api/v1/admin/pending-accounts/${account.id}/reject`);
      toast.success(`${account.name} rejected`);
      setPendingAccounts((prev) => prev.filter((a) => a.id !== account.id));
    } catch (error) {
      console.error('Failed to reject account:', error);
    } finally {
      setProcessingId(null);
    }
  };

  const handleAddToWorkspace = async (account: ActiveAccount) => {
    setProcessingId(account.id);
    try {
      await axiosInstance.post(`/api/v1/admin/accounts/${account.id}/add-to-workspace`);
      toast.success(`${account.name} added to your workspace`);
      setActiveAccounts((prev) =>
        prev.map((a) => (a.id === account.id ? { ...a, in_workspace: true } : a))
      );
    } catch (error) {
      console.error('Failed to add account to workspace:', error);
    } finally {
      setProcessingId(null);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    );
  }

  if (forbidden) {
    return (
      <div className="flex flex-col items-center justify-center h-64 text-center">
        <ShieldAlert className="w-12 h-12 text-slate-300 mb-4" />
        <p className="text-lg font-medium text-slate-900 mb-1">Access restricted</p>
        <p className="text-sm text-slate-500">Only platform administrators can manage account access.</p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Pending Requests</h1>
        <p className="mt-1 text-sm text-slate-500">
          Review new account registrations and manage who has access to your workspace's data
        </p>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 sm:w-fit">
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between gap-6">
            <div>
              <p className="text-sm text-slate-500">Awaiting Review</p>
              <p className="text-2xl font-bold text-amber-600 mt-1">{pendingAccounts.length}</p>
            </div>
            <div className="bg-amber-50 rounded-xl p-3">
              <UserCheck className="w-6 h-6 text-amber-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between gap-6">
            <div>
              <p className="text-sm text-slate-500">Active Accounts</p>
              <p className="text-2xl font-bold text-blue-600 mt-1">{activeAccounts.length}</p>
            </div>
            <div className="bg-blue-50 rounded-xl p-3">
              <Users className="w-6 h-6 text-blue-600" />
            </div>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="border-b border-slate-200">
        <nav className="-mb-px flex space-x-8">
          <button
            onClick={() => setActiveTab('pending')}
            className={`${
              activeTab === 'pending'
                ? 'border-primary-600 text-primary-600'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors`}
          >
            Pending Requests
          </button>
          <button
            onClick={() => setActiveTab('active')}
            className={`${
              activeTab === 'active'
                ? 'border-primary-600 text-primary-600'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors`}
          >
            Active Users
          </button>
        </nav>
      </div>

      {/* Pending Accounts Table */}
      {activeTab === 'pending' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100">
              <thead className="bg-slate-50/80">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Name
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Email
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Workspace
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Requested
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-slate-100">
                {pendingAccounts.map((account) => (
                  <tr key={account.id} className="hover:bg-slate-50/70 transition-colors">
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                      {account.name}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {account.email}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {account.tenant_name || '-'}
                      {account.role && <div className="text-xs text-slate-400">{account.role}</div>}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {account.created_at ? format(new Date(account.created_at), 'MMM dd, yyyy HH:mm') : '-'}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm">
                      <div className="flex items-center gap-3">
                        <button
                          onClick={() => handleApprove(account)}
                          disabled={processingId === account.id}
                          className="flex items-center px-3 py-1.5 bg-emerald-600 text-white rounded-lg text-xs font-semibold hover:bg-emerald-700 transition disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          <Check className="w-3.5 h-3.5 mr-1" />
                          Approve
                        </button>
                        <button
                          onClick={() => handleReject(account)}
                          disabled={processingId === account.id}
                          className="flex items-center px-3 py-1.5 bg-red-50 text-red-700 rounded-lg text-xs font-semibold hover:bg-red-100 transition disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          <X className="w-3.5 h-3.5 mr-1" />
                          Reject
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {pendingAccounts.length === 0 && (
            <div className="text-center py-12">
              <UserCheck className="w-12 h-12 text-slate-300 mx-auto mb-4" />
              <p className="text-slate-500">No pending requests</p>
            </div>
          )}
        </div>
      )}

      {/* Active Accounts Table */}
      {activeTab === 'active' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100">
              <thead className="bg-slate-50/80">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Name
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Email
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Joined
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Workspace Access
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-slate-100">
                {activeAccounts.map((account) => (
                  <tr key={account.id} className="hover:bg-slate-50/70 transition-colors">
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                      {account.name}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {account.email}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {account.created_at ? format(new Date(account.created_at), 'MMM dd, yyyy') : '-'}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <span
                        className={`px-2.5 py-1 text-xs font-semibold rounded-full ${
                          account.in_workspace
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {account.in_workspace ? 'In your workspace' : 'Not in your workspace'}
                      </span>
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm">
                      {!account.in_workspace && (
                        <button
                          onClick={() => handleAddToWorkspace(account)}
                          disabled={processingId === account.id}
                          className="flex items-center px-3 py-1.5 bg-gradient-brand text-white rounded-lg text-xs font-semibold shadow-soft hover:brightness-110 transition disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          <UserPlus className="w-3.5 h-3.5 mr-1" />
                          Add to Workspace
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {activeAccounts.length === 0 && (
            <div className="text-center py-12">
              <Users className="w-12 h-12 text-slate-300 mx-auto mb-4" />
              <p className="text-slate-500">No active accounts yet</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
