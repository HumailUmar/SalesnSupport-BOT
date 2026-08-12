import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { authService } from '@/services/authService';
import toast from 'react-hot-toast';
import { Lock, Mail, User as UserIcon, Bot, MailCheck } from 'lucide-react';

export const Register: React.FC = () => {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [registered, setRegistered] = useState(false);
  const navigate = useNavigate();

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    if (password !== confirmPassword) {
      toast.error('Passwords do not match');
      return;
    }

    if (password.length < 12) {
      toast.error('Password must be at least 12 characters long');
      return;
    }

    // Check for password complexity
    const hasUppercase = /[A-Z]/.test(password);
    const hasLowercase = /[a-z]/.test(password);
    const hasNumber = /[0-9]/.test(password);
    const hasSpecial = /[!@#$%^&*()_+\-=\[\]{};':"\\|,.<>\/?]/.test(password);

    if (!hasUppercase || !hasLowercase || !hasNumber || !hasSpecial) {
      toast.error('Password must contain uppercase, lowercase, number, and special character');
      return;
    }

    setIsLoading(true);

    try {
      // Registration never logs the user in — the account starts INACTIVE until
      // it's verified by email or approved by an admin, so there's no session to
      // start yet. Show the pending state instead of redirecting to the dashboard.
      const response = await authService.register({ name, email, password });
      if (response.success) {
        setRegistered(true);
        toast.success(response.message || 'Registration successful!');
      } else {
        throw new Error('Registration failed');
      }
    } catch (error: any) {
      console.error('Registration error:', error);
      // Error toast is handled by axios interceptor
    } finally {
      setIsLoading(false);
    }
  };

  if (registered) {
    return (
      <div className="min-h-screen bg-[#211a3e] flex items-center justify-center px-4 py-12 relative overflow-hidden">
        <div className="pointer-events-none absolute -top-40 -left-32 w-[32rem] h-[32rem] bg-primary-600/30 rounded-full blur-3xl" />
        <div className="pointer-events-none absolute -bottom-40 -right-32 w-[32rem] h-[32rem] bg-primary-400/20 rounded-full blur-3xl" />

        <div className="max-w-md w-full relative">
          <div className="bg-white rounded-2xl shadow-elevated p-8 border border-white/10 text-center">
            <div className="inline-flex items-center justify-center w-16 h-16 bg-gradient-brand rounded-2xl mb-4 shadow-elevated">
              <MailCheck className="w-9 h-9 text-white" />
            </div>
            <h1 className="text-2xl font-bold text-slate-900 mb-2 tracking-tight">Account Created</h1>
            <p className="text-slate-600 mb-1">Your account has been created and is pending verification.</p>
            <p className="text-slate-500 text-sm mb-6">
              Check your email for a verification link, or wait for an administrator to approve your account.
              You'll be able to sign in once it's active.
            </p>
            <button
              onClick={() => navigate('/login')}
              className="w-full bg-gradient-brand text-white py-3 rounded-xl font-medium shadow-elevated hover:brightness-110 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:ring-offset-2 transition-all"
            >
              Back to Sign In
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#211a3e] flex items-center justify-center px-4 py-12 relative overflow-hidden">
      {/* Decorative background glow */}
      <div className="pointer-events-none absolute -top-40 -left-32 w-[32rem] h-[32rem] bg-primary-600/30 rounded-full blur-3xl" />
      <div className="pointer-events-none absolute -bottom-40 -right-32 w-[32rem] h-[32rem] bg-primary-400/20 rounded-full blur-3xl" />

      <div className="max-w-md w-full relative">
        <div className="bg-white rounded-2xl shadow-elevated p-8 border border-white/10">
          {/* Logo and Title */}
          <div className="text-center mb-8">
            <div className="inline-flex items-center justify-center w-16 h-16 bg-gradient-brand rounded-2xl mb-4 shadow-elevated">
              <Bot className="w-9 h-9 text-white" />
            </div>
            <h1 className="text-2xl font-bold text-slate-900 mb-1 tracking-tight">Create Account</h1>
            <p className="text-slate-500 text-sm">Join Sales & Support Bot Admin</p>
          </div>

          {/* Registration Form */}
          <form onSubmit={handleSubmit} className="space-y-5">
            <div>
              <label htmlFor="name" className="block text-sm font-medium text-slate-700 mb-2">
                Full Name
              </label>
              <div className="relative">
                <UserIcon className="absolute left-3.5 top-1/2 transform -translate-y-1/2 text-slate-400 w-5 h-5" />
                <input
                  id="name"
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                  className="w-full pl-11 pr-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none transition"
                  placeholder="John Doe"
                />
              </div>
            </div>

            <div>
              <label htmlFor="email" className="block text-sm font-medium text-slate-700 mb-2">
                Email Address
              </label>
              <div className="relative">
                <Mail className="absolute left-3.5 top-1/2 transform -translate-y-1/2 text-slate-400 w-5 h-5" />
                <input
                  id="email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                  className="w-full pl-11 pr-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none transition"
                  placeholder="admin@example.com"
                />
              </div>
            </div>

            <div>
              <label htmlFor="password" className="block text-sm font-medium text-slate-700 mb-2">
                Password
              </label>
              <div className="relative">
                <Lock className="absolute left-3.5 top-1/2 transform -translate-y-1/2 text-slate-400 w-5 h-5" />
                <input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  minLength={12}
                  className="w-full pl-11 pr-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none transition"
                  placeholder="••••••••••••"
                />
              </div>
              <p className="text-xs text-slate-500 mt-1.5">Must be at least 12 characters with uppercase, lowercase, number, and special character</p>
            </div>

            <div>
              <label htmlFor="confirmPassword" className="block text-sm font-medium text-slate-700 mb-2">
                Confirm Password
              </label>
              <div className="relative">
                <Lock className="absolute left-3.5 top-1/2 transform -translate-y-1/2 text-slate-400 w-5 h-5" />
                <input
                  id="confirmPassword"
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                  className="w-full pl-11 pr-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-transparent outline-none transition"
                  placeholder="••••••••"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={isLoading}
              className="w-full bg-gradient-brand text-white py-3 rounded-xl font-medium shadow-elevated hover:brightness-110 focus:outline-none focus:ring-2 focus:ring-primary-500 focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed transition-all"
            >
              {isLoading ? 'Creating account...' : 'Sign Up'}
            </button>
          </form>

          <div className="mt-6 text-center">
            <p className="text-sm text-slate-500">
              Already have an account?{' '}
              <Link to="/login" className="text-primary-600 hover:text-primary-700 font-medium">
                Sign in
              </Link>
            </p>
          </div>
        </div>

        <p className="text-center text-sm text-slate-400 mt-6">
          © 2026 Sales & Support Bot. All rights reserved.
        </p>
      </div>
    </div>
  );
};
