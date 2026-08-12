import React, { useState, useEffect } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { AutomationSequence, AutomationExecution } from '@/types';
import { Zap, Play, Pause, StopCircle, Clock } from 'lucide-react';
import { format } from 'date-fns';
import toast from 'react-hot-toast';

export const Automation: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [sequences, setSequences] = useState<AutomationSequence[]>([]);
  const [executions, setExecutions] = useState<AutomationExecution[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState<'sequences' | 'executions'>('sequences');

  useEffect(() => {
    fetchSequences();
    fetchExecutions();
  }, [botId]);

  const fetchSequences = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/automation/sequences', { params: { bot_id: botId } });
      setSequences(response.data);
    } catch (error) {
      console.error('Failed to fetch sequences:', error);
    } finally {
      setLoading(false);
    }
  };

  const fetchExecutions = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/automation/executions', { params: { bot_id: botId } });
      setExecutions(response.data);
    } catch (error) {
      console.error('Failed to fetch executions:', error);
    }
  };

  const handleStopExecution = async (conversationId: string) => {
    try {
      await axiosInstance.post(`/api/v1/engine-room/automation/stop/${conversationId}`);
      toast.success('Automation stopped');
      fetchExecutions();
    } catch (error) {
      console.error('Failed to stop automation:', error);
    }
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'active':
        return 'bg-emerald-50 text-emerald-700';
      case 'paused':
        return 'bg-amber-50 text-amber-700';
      case 'completed':
        return 'bg-blue-50 text-blue-700';
      case 'stopped':
        return 'bg-slate-100 text-slate-600';
      default:
        return 'bg-slate-100 text-slate-600';
    }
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
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Automation</h1>
        <p className="mt-1 text-sm text-slate-500">Manage automated follow-up sequences</p>
      </div>

      {/* Stats Cards */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Active Sequences</p>
              <p className="text-2xl font-bold text-emerald-600 mt-1">
                {sequences.filter((s) => s.is_active).length}
              </p>
            </div>
            <div className="bg-emerald-50 rounded-xl p-3">
              <Zap className="w-6 h-6 text-emerald-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Running Executions</p>
              <p className="text-2xl font-bold text-blue-600 mt-1">
                {executions.filter((e) => e.status === 'active').length}
              </p>
            </div>
            <div className="bg-blue-50 rounded-xl p-3">
              <Play className="w-6 h-6 text-blue-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Paused</p>
              <p className="text-2xl font-bold text-amber-600 mt-1">
                {executions.filter((e) => e.status === 'paused').length}
              </p>
            </div>
            <div className="bg-amber-50 rounded-xl p-3">
              <Pause className="w-6 h-6 text-amber-600" />
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm text-slate-500">Completed</p>
              <p className="text-2xl font-bold text-slate-600 mt-1">
                {executions.filter((e) => e.status === 'completed').length}
              </p>
            </div>
            <div className="bg-slate-100 rounded-xl p-3">
              <Clock className="w-6 h-6 text-slate-600" />
            </div>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="border-b border-slate-200">
        <nav className="-mb-px flex space-x-8">
          <button
            onClick={() => setActiveTab('sequences')}
            className={`${
              activeTab === 'sequences'
                ? 'border-primary-600 text-primary-600'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors`}
          >
            Sequences
          </button>
          <button
            onClick={() => setActiveTab('executions')}
            className={`${
              activeTab === 'executions'
                ? 'border-primary-600 text-primary-600'
                : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
            } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors`}
          >
            Active Executions
          </button>
        </nav>
      </div>

      {/* Sequences Tab */}
      {activeTab === 'sequences' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100">
              <thead className="bg-slate-50/80">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Sequence Name
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Trigger Event
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Client Type
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Total Steps
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Status
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Created
                  </th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-slate-100">
                {sequences.map((sequence) => (
                  <tr key={sequence.id} className="hover:bg-slate-50/70 transition-colors">
                    <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                      {sequence.name}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500 capitalize">
                      {sequence.trigger_event.replace('_', ' ')}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500 capitalize">
                      {sequence.client_type}
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {sequence.total_steps} steps
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <span
                        className={`px-2.5 py-1 text-xs font-semibold rounded-full ${
                          sequence.is_active
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {sequence.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                      {format(new Date(sequence.created_at), 'MMM dd, yyyy')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {sequences.length === 0 && (
            <div className="text-center py-12">
              <Zap className="w-12 h-12 text-slate-300 mx-auto mb-4" />
              <p className="text-slate-500">No automation sequences found</p>
            </div>
          )}
        </div>
      )}

      {/* Executions Tab */}
      {activeTab === 'executions' && (
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-100">
              <thead className="bg-slate-50/80">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Conversation ID
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Client ID
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Progress
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Status
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Next Run
                  </th>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-slate-100">
                {executions.map((execution) => {
                  const progress = (execution.current_step / execution.total_steps) * 100;
                  return (
                    <tr key={execution.id} className="hover:bg-slate-50/70 transition-colors">
                      <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-slate-900">
                        {execution.conversation_id}
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                        {execution.client_id}
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <div className="flex items-center space-x-2">
                          <div className="flex-1 w-32 bg-slate-100 rounded-full h-2">
                            <div
                              className="bg-gradient-brand h-2 rounded-full transition-all"
                              style={{ width: `${progress}%` }}
                            />
                          </div>
                          <span className="text-xs text-slate-500">
                            {execution.current_step}/{execution.total_steps}
                          </span>
                        </div>
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <span className={`px-2.5 py-1 text-xs font-semibold rounded-full ${getStatusColor(execution.status)}`}>
                          {execution.status}
                        </span>
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm text-slate-500">
                        {execution.next_run_at
                          ? format(new Date(execution.next_run_at), 'MMM dd, HH:mm')
                          : '-'}
                      </td>
                      <td className="px-6 py-4 whitespace-nowrap text-sm">
                        {execution.status === 'active' && (
                          <button
                            onClick={() => handleStopExecution(execution.conversation_id)}
                            className="flex items-center text-red-600 hover:text-red-700 font-medium"
                          >
                            <StopCircle className="w-4 h-4 mr-1" />
                            Stop
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {executions.length === 0 && (
            <div className="text-center py-12">
              <Clock className="w-12 h-12 text-slate-300 mx-auto mb-4" />
              <p className="text-slate-500">No active executions found</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
