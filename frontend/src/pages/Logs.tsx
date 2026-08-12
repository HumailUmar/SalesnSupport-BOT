import React, { useState } from 'react';
// MessageSquare went with the Negotiations tab — the page below still imports
// its own icons, so nothing else needs it here.
import { CreditCard, Calendar, Zap } from 'lucide-react';
import { Negotiations } from './Negotiations';
import { Payments } from './Payments';
import { Instalments } from './Instalments';
import { Automation } from './Automation';

/**
 * Logs — the read-mostly activity records, gathered in one place.
 *
 * Negotiations, Payments, Instalments and Automation used to be four separate
 * sidebar entries. They are operational history rather than configuration, so
 * they live here as sections while the sidebar keeps only the pages an admin
 * actually sets things up on.
 *
 * Each section renders the existing full page component unchanged — same data,
 * same behaviour, one navigation entry.
 */

type LogSection = 'negotiations' | 'payments' | 'instalments' | 'automation';

/**
 * The tabs actually offered. `negotiations` is deliberately absent: the
 * section is not wanted in Logs, but the page itself is kept intact (imported
 * and rendered below, and still a valid `LogSection`) so restoring it is a
 * one-line change here rather than a rewrite.
 */
const SECTIONS: { id: LogSection; name: string; icon: React.ElementType }[] = [
  { id: 'payments', name: 'Payments', icon: CreditCard },
  { id: 'instalments', name: 'Instalments', icon: Calendar },
  { id: 'automation', name: 'Automation', icon: Zap },
];

export const Logs: React.FC = () => {
  const [section, setSection] = useState<LogSection>('payments');

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Logs</h1>
        <p className="mt-1 text-sm text-slate-500">
          Activity records for this bot — payments, instalment plans and automation runs.
        </p>
      </div>

      <div className="border-b border-slate-200">
        <nav className="-mb-px flex space-x-8 overflow-x-auto">
          {SECTIONS.map((tab) => (
            <button
              key={tab.id}
              onClick={() => setSection(tab.id)}
              className={`${
                section === tab.id
                  ? 'border-primary-600 text-primary-600'
                  : 'border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300'
              } flex items-center whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm transition-colors`}
            >
              <tab.icon className="w-4 h-4 mr-2" />
              {tab.name}
            </button>
          ))}
        </nav>
      </div>

      {/* The section components are full pages with their own headers and data
          fetching — mounted one at a time so only the visible section loads.
          Negotiations is unreachable while it is off the tab list above; the
          branch stays so the page keeps working the moment it returns. */}
      {section === 'negotiations' && <Negotiations />}
      {section === 'payments' && <Payments />}
      {section === 'instalments' && <Instalments />}
      {section === 'automation' && <Automation />}
    </div>
  );
};
