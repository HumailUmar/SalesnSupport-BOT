import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { Negotiation } from '@/types';
import { MessageSquare, ArrowRight, Clock, CheckCircle, XCircle } from 'lucide-react';
import { format } from 'date-fns';

export const Negotiations: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [negotiations, setNegotiations] = useState<Negotiation[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<string>('all');

  useEffect(() => {
    fetchNegotiations();
  }, [botId]);

  const fetchNegotiations = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/negotiation/list', { params: { bot_id: botId } });
      setNegotiations(response.data);
    } catch (error) {
      console.error('Failed to fetch negotiations:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleAdvance = async (conversationId: string) => {
    try {
      await axiosInstance.post('/api/v1/engine-room/negotiation/advance', {
        conversation_id: conversationId,
        client_objection: 'Price is high',
      });
      fetchNegotiations();
    } catch (error) {
      console.error('Failed to advance negotiation:', error);
    }
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'active':
        return 'bg-blue-50 text-blue-700';
      case 'closed_won':
        return 'bg-emerald-50 text-emerald-700';
      case 'closed_lost':
        return 'bg-red-50 text-red-700';
      case 'escalated':
        return 'bg-amber-50 text-amber-700';
      default:
        return 'bg-slate-100 text-slate-600';
    }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case 'active':
        return <Clock className="w-4 h-4" />;
      case 'closed_won':
        return <CheckCircle className="w-4 h-4" />;
      case 'closed_lost':
        return <XCircle className="w-4 h-4" />;
      default:
        return <MessageSquare className="w-4 h-4" />;
    }
  };

  const filteredNegotiations = statusFilter === 'all'
    ? negotiations
    : negotiations.filter((n) => n.status === statusFilter);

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
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Negotiations</h1>
          <p className="mt-1 text-sm text-slate-500">Track and manage active price negotiations</p>
        </div>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-4 py-2.5 bg-white border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition shadow-soft"
        >
          <option value="all">All Status</option>
          <option value="active">Active</option>
          <option value="closed_won">Closed Won</option>
          <option value="closed_lost">Closed Lost</option>
          <option value="escalated">Escalated</option>
        </select>
      </div>

      {/* Stats Cards */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Active</p>
              <p className="text-2xl font-bold text-blue-600 mt-1">
                {negotiations.filter((n) => n.status === 'active').length}
              </p>
            </div>
            <div className="bg-blue-50 rounded-xl p-3">
              <Clock className="w-6 h-6 text-blue-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Closed Won</p>
              <p className="text-2xl font-bold text-emerald-600 mt-1">
                {negotiations.filter((n) => n.status === 'closed_won').length}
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
              <p className="text-sm text-slate-500">Closed Lost</p>
              <p className="text-2xl font-bold text-red-600 mt-1">
                {negotiations.filter((n) => n.status === 'closed_lost').length}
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
              <p className="text-sm text-slate-500">Escalated</p>
              <p className="text-2xl font-bold text-amber-600 mt-1">
                {negotiations.filter((n) => n.status === 'escalated').length}
              </p>
            </div>
            <div className="bg-amber-50 rounded-xl p-3">
              <MessageSquare className="w-6 h-6 text-amber-600" />
            </div>
          </div>
        </div>
      </div>

      {/* Negotiations List */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-100">
            <thead className="bg-slate-50/80">
              <tr>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Conversation
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Task
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Stage
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Current Price
                </th>
                <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                  Initial Price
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
              {filteredNegotiations.map((negotiation) => (
                <tr key={negotiation.id} className="hover:bg-slate-50/70 transition-colors">
                  <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                    {negotiation.conversation_id}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                    {negotiation.task_name}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap">
                    <div className="flex items-center">
                      <div className="bg-primary-50 text-primary-700 px-3 py-1 rounded-full text-xs font-semibold">
                        Stage {negotiation.current_stage}/13
                      </div>
                    </div>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm font-semibold text-slate-900">
                    AED {negotiation.current_price.toLocaleString()}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                    AED {negotiation.initial_price.toLocaleString()}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap">
                    <span className={`flex items-center w-fit space-x-1 px-2.5 py-1 text-xs font-semibold rounded-full ${getStatusColor(negotiation.status)}`}>
                      {getStatusIcon(negotiation.status)}
                      <span>{negotiation.status.replace('_', ' ')}</span>
                    </span>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                    {format(new Date(negotiation.created_at), 'MMM dd, yyyy')}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm">
                    {negotiation.status === 'active' && (
                      <button
                        onClick={() => handleAdvance(negotiation.conversation_id)}
                        className="flex items-center text-primary-600 hover:text-primary-700 font-medium"
                      >
                        Advance
                        <ArrowRight className="w-4 h-4 ml-1" />
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {filteredNegotiations.length === 0 && (
          <div className="text-center py-12">
            <MessageSquare className="w-12 h-12 text-slate-300 mx-auto mb-4" />
            <p className="text-slate-500">No negotiations found</p>
          </div>
        )}
      </div>
    </div>
  );
};
