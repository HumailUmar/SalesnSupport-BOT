import React, { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { DashboardStats, RecentActivity } from '@/types';
import {
  DollarSign,
  MessageSquare,
  CreditCard,
  Users,
  Calendar,
  TrendingUp,
  TrendingDown,
  AlertCircle,
  CheckCircle,
} from 'lucide-react';
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, PieChart, Pie, Cell } from 'recharts';
import { formatDistanceToNow } from 'date-fns';

const COLORS = ['#2a78d6', '#1baf7a', '#eda100', '#008300'];

const formatChange = (value: number, isPercent = false): string => {
  const sign = value > 0 ? '+' : '';
  return isPercent ? `${sign}${value}%` : `${sign}${value}`;
};

const ACTIVITY_ICON = {
  payment: { icon: CheckCircle, iconBg: 'bg-emerald-50', color: 'text-emerald-600' },
  negotiation: { icon: MessageSquare, iconBg: 'bg-blue-50', color: 'text-blue-600' },
  alert: { icon: AlertCircle, iconBg: 'bg-red-50', color: 'text-red-600' },
  automation: { icon: TrendingUp, iconBg: 'bg-teal-50', color: 'text-teal-600' },
} as const;

export const Dashboard: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [activities, setActivities] = useState<RecentActivity[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchStats();
    fetchRecentActivity();
  }, [botId]);

  const fetchStats = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/dashboard/stats', { params: { bot_id: botId } });
      setStats(response.data);
    } catch (error) {
      console.error('Failed to fetch stats:', error);
    } finally {
      setLoading(false);
    }
  };

  const fetchRecentActivity = async () => {
    try {
      const response = await axiosInstance.get('/api/v1/engine-room/dashboard/recent-activity', { params: { bot_id: botId } });
      setActivities(response.data);
    } catch (error) {
      console.error('Failed to fetch recent activity:', error);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary-600"></div>
      </div>
    );
  }

  const statCards = [
    {
      name: 'Total Revenue',
      value: `AED ${stats?.total_revenue?.toLocaleString() || 0}`,
      icon: DollarSign,
      iconBg: 'bg-emerald-50',
      iconText: 'text-emerald-600',
      change: formatChange(stats?.total_revenue_change ?? 0, true),
    },
    {
      name: 'Active Negotiations',
      value: stats?.active_negotiations || 0,
      icon: MessageSquare,
      iconBg: 'bg-blue-50',
      iconText: 'text-blue-600',
      change: formatChange(stats?.active_negotiations_change ?? 0),
    },
    {
      name: 'Pending Payments',
      value: stats?.pending_payments || 0,
      icon: CreditCard,
      iconBg: 'bg-amber-50',
      iconText: 'text-amber-600',
      change: formatChange(stats?.pending_payments_change ?? 0),
    },
    {
      name: 'Total Clients',
      value: stats?.total_clients || 0,
      icon: Users,
      iconBg: 'bg-primary-50',
      iconText: 'text-primary-600',
      change: formatChange(stats?.total_clients_change ?? 0),
    },
    {
      name: 'Active Instalments',
      value: stats?.active_instalments || 0,
      icon: Calendar,
      iconBg: 'bg-indigo-50',
      iconText: 'text-indigo-600',
      change: formatChange(stats?.active_instalments_change ?? 0),
    },
    {
      name: 'Overdue Instalments',
      value: stats?.overdue_instalments || 0,
      icon: AlertCircle,
      iconBg: 'bg-red-50',
      iconText: 'text-red-600',
      change: formatChange(stats?.overdue_instalments_change ?? 0),
    },
    {
      name: 'Active Automations',
      value: stats?.automation_active || 0,
      icon: TrendingUp,
      iconBg: 'bg-teal-50',
      iconText: 'text-teal-600',
      change: formatChange(stats?.automation_active_change ?? 0),
    },
    {
      name: 'Total Conversations',
      value: stats?.total_conversations || 0,
      icon: MessageSquare,
      iconBg: 'bg-cyan-50',
      iconText: 'text-cyan-600',
      change: formatChange(stats?.total_conversations_change ?? 0),
    },
  ];

  const revenueData = stats?.revenue_trend || [];
  const statusData = stats?.status_distribution || [];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Dashboard Overview</h1>
        <p className="mt-1 text-sm text-slate-500">
          Welcome back! Here's what's happening with your sales bot today.
        </p>
      </div>

      {/* Stats Grid */}
      <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-4">
        {statCards.map((stat) => {
          const isNegative = stat.change.startsWith('-');
          const TrendIcon = isNegative ? TrendingDown : TrendingUp;
          return (
            <div
              key={stat.name}
              className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6 hover:shadow-card hover:-translate-y-0.5 transition-all duration-200"
            >
              <div className="flex items-center justify-between">
                <div className="flex-1">
                  <p className="text-sm font-medium text-slate-500">{stat.name}</p>
                  <p className="mt-2 text-2xl font-bold text-slate-900 tracking-tight">{stat.value}</p>
                  <p className={`mt-2 text-xs font-medium flex items-center ${isNegative ? 'text-red-600' : 'text-emerald-600'}`}>
                    <TrendIcon className="w-3.5 h-3.5 mr-1" />
                    {stat.change} from last month
                  </p>
                </div>
                <div className={`${stat.iconBg} rounded-xl p-3`}>
                  <stat.icon className={`w-5 h-5 ${stat.iconText}`} />
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Charts Section */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Revenue Chart */}
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">Revenue Trend</h3>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={revenueData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e1e0d9" vertical={false} />
              <XAxis dataKey="month" stroke="#898781" tickLine={false} axisLine={{ stroke: '#e1e0d9' }} fontSize={12} />
              <YAxis stroke="#898781" tickLine={false} axisLine={false} fontSize={12} />
              <Tooltip
                contentStyle={{ borderRadius: 12, border: '1px solid #e1e0d9', boxShadow: '0 4px 16px -4px rgba(15,15,40,0.12)' }}
              />
              <Bar dataKey="revenue" fill="#4a3aa7" radius={[6, 6, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>

        {/* Status Distribution */}
        <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 p-6">
          <h3 className="text-base font-semibold text-slate-900 mb-4">Order Status Distribution</h3>
          <ResponsiveContainer width="100%" height={300}>
            <PieChart>
              <Pie
                data={statusData}
                cx="50%"
                cy="50%"
                labelLine={false}
                label={({ name, percent }) => `${name} ${(percent * 100).toFixed(0)}%`}
                outerRadius={80}
                paddingAngle={2}
                dataKey="value"
              >
                {statusData.map((_, index) => (
                  <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} stroke="#fff" strokeWidth={2} />
                ))}
              </Pie>
              <Tooltip
                contentStyle={{ borderRadius: 12, border: '1px solid #e1e0d9', boxShadow: '0 4px 16px -4px rgba(15,15,40,0.12)' }}
              />
            </PieChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Recent Activity */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-200/70 overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-100">
          <h3 className="text-base font-semibold text-slate-900">Recent Activity</h3>
        </div>
        <div className="divide-y divide-slate-100">
          {activities.map((activity) => {
            const style = ACTIVITY_ICON[activity.type] || ACTIVITY_ICON.negotiation;
            return (
              <div key={activity.id} className="px-6 py-4 hover:bg-slate-50/70 transition-colors">
                <div className="flex items-start">
                  <div className={`flex-shrink-0 rounded-lg p-2 ${style.iconBg}`}>
                    <style.icon className={`w-4 h-4 ${style.color}`} />
                  </div>
                  <div className="ml-4 flex-1">
                    <p className="text-sm font-medium text-slate-900">{activity.message}</p>
                    <p className="text-xs text-slate-500 mt-1">
                      {formatDistanceToNow(new Date(activity.timestamp), { addSuffix: true })}
                    </p>
                  </div>
                  {activity.amount !== null && (
                    <span className="text-sm font-semibold text-emerald-600">
                      AED {activity.amount.toLocaleString()}
                    </span>
                  )}
                </div>
              </div>
            );
          })}
          {activities.length === 0 && (
            <div className="text-center py-12">
              <p className="text-slate-500">No recent activity</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
