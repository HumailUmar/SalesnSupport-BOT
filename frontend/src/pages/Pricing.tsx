import React, { useState, useEffect, useMemo } from 'react';
import { useParams } from 'react-router-dom';
import axiosInstance from '@/lib/axios';
import { Upload, DollarSign, Search, Plus, Trash2, X, Check } from 'lucide-react';
import toast from 'react-hot-toast';

/**
 * Pricing — driven entirely by whatever keys this bot's own pricing table uses.
 *
 * The previous version hardcoded one business's shape: University / Degree /
 * Task Name / Extra Amount 1 / Extra Amount 2 / Fixed Cost columns, a UAE-vs-
 * International region selector, and an upload dialog instructing admins to
 * name their sheets "UAE" and "International" (down to a literal
 * "e.g., University of Leicester" placeholder). A dealership or a clinic had
 * nowhere to put their data.
 *
 * Now the table columns, the add-item form, and the import mapping all come
 * from `GET /pricing-items/schema` — the union of attribute and price-point
 * keys actually present in this bot's rows. A brand-new bot starts with no
 * columns at all and defines them by adding its first item or importing a file.
 */

interface PricingItem {
  id: string;
  name: string;
  segment: string | null;
  attributes: Record<string, string>;
  price_points: Record<string, number>;
  floor_price_point: string | null;
  currency: string;
  is_active: boolean;
}

interface PricingSchema {
  attribute_keys: string[];
  price_point_keys: string[];
  segments: string[];
  item_count: number;
}

interface ExcelColumn {
  name: string;
  suggested_role: string;
  sample_values: string[];
}

interface ExcelSheet {
  sheet_name: string;
  row_count: number;
  columns: ExcelColumn[];
  preview: Record<string, string>[];
}

/** Per-column decision in the import mapping step. `ignore` matters as much as
 *  the other two — spreadsheets carry notes and internal reference columns that
 *  belong in neither bucket. */
type ColumnRole = 'attribute' | 'price_point' | 'ignore';

interface ColumnDecision {
  role: ColumnRole;
  /** Price-point key this column becomes. Defaults to a slug of the column name. */
  key: string;
}

const EMPTY_SCHEMA: PricingSchema = {
  attribute_keys: [],
  price_point_keys: [],
  segments: [],
  item_count: 0,
};

const slugify = (value: string) =>
  value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');

export const Pricing: React.FC = () => {
  const { botId } = useParams<{ botId: string }>();
  const [items, setItems] = useState<PricingItem[]>([]);
  const [schema, setSchema] = useState<PricingSchema>(EMPTY_SCHEMA);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState('');
  const [segmentFilter, setSegmentFilter] = useState<string>('all');
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const [showAddItem, setShowAddItem] = useState(false);
  const [addingItem, setAddingItem] = useState(false);
  const [newName, setNewName] = useState('');
  const [newSegment, setNewSegment] = useState('');
  const [newAttributes, setNewAttributes] = useState<Record<string, string>>({});
  const [newPricePoints, setNewPricePoints] = useState<Record<string, string>>({});
  const [extraAttrKey, setExtraAttrKey] = useState('');
  const [extraPointKey, setExtraPointKey] = useState('');
  const [newFloor, setNewFloor] = useState('');

  const [showImport, setShowImport] = useState(false);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [inspecting, setInspecting] = useState(false);
  const [importing, setImporting] = useState(false);
  const [sheets, setSheets] = useState<ExcelSheet[]>([]);
  const [decisions, setDecisions] = useState<Record<string, ColumnDecision>>({});
  const [nameColumn, setNameColumn] = useState('');
  const [importFloor, setImportFloor] = useState('');
  const [replaceExisting, setReplaceExisting] = useState(true);
  const [importErrors, setImportErrors] = useState<string[]>([]);

  useEffect(() => {
    fetchAll();
  }, [botId]);

  const fetchAll = async () => {
    setLoading(true);
    try {
      const [itemsRes, schemaRes] = await Promise.all([
        axiosInstance.get('/api/v1/engine-room/pricing-items', { params: { bot_id: botId } }),
        axiosInstance.get('/api/v1/engine-room/pricing-items/schema', { params: { bot_id: botId } }),
      ]);
      setItems(itemsRes.data);
      setSchema(schemaRes.data);
    } catch (error) {
      console.error('Failed to fetch pricing:', error);
      toast.error('Failed to load pricing');
    } finally {
      setLoading(false);
    }
  };

  const filtered = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    return items.filter((item) => {
      if (segmentFilter !== 'all' && (item.segment || '') !== segmentFilter) return false;
      if (!term) return true;
      const haystack = [item.name, item.segment || '', ...Object.values(item.attributes)]
        .join(' ')
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [items, searchTerm, segmentFilter]);

  const handleDelete = async (id: string) => {
    setDeletingId(id);
    try {
      await axiosInstance.delete(`/api/v1/engine-room/pricing-items/${id}`, {
        params: { bot_id: botId },
      });
      toast.success('Item removed');
      await fetchAll();
    } catch (error) {
      console.error('Failed to delete item:', error);
      toast.error('Failed to remove item');
    } finally {
      setDeletingId(null);
    }
  };

  const openAddItem = () => {
    // Pre-seed the form with the keys this bot already uses, so adding a second
    // item doesn't mean retyping the shape of the first.
    setNewName('');
    setNewSegment('');
    setNewAttributes(Object.fromEntries(schema.attribute_keys.map((k) => [k, ''])));
    setNewPricePoints(Object.fromEntries(schema.price_point_keys.map((k) => [k, ''])));
    setNewFloor('');
    setExtraAttrKey('');
    setExtraPointKey('');
    setShowAddItem(true);
  };

  const handleAddItem = async () => {
    if (!newName.trim()) {
      toast.error('Name is required');
      return;
    }

    const price_points: Record<string, number> = {};
    for (const [key, raw] of Object.entries(newPricePoints)) {
      if (raw.trim() === '') continue;
      const parsed = Number(raw);
      if (Number.isNaN(parsed)) {
        toast.error(`"${key}" must be a number`);
        return;
      }
      price_points[key] = parsed;
    }
    if (Object.keys(price_points).length === 0) {
      toast.error('At least one price is required');
      return;
    }
    if (newFloor && !(newFloor in price_points)) {
      toast.error(`Floor "${newFloor}" has no price set`);
      return;
    }

    const attributes: Record<string, string> = {};
    for (const [key, value] of Object.entries(newAttributes)) {
      if (value.trim() !== '') attributes[key] = value.trim();
    }

    setAddingItem(true);
    try {
      await axiosInstance.post(
        '/api/v1/engine-room/pricing-items',
        {
          name: newName.trim(),
          segment: newSegment.trim() || null,
          attributes,
          price_points,
          floor_price_point: newFloor || null,
        },
        { params: { bot_id: botId } }
      );
      toast.success('Item added');
      setShowAddItem(false);
      await fetchAll();
    } catch (error: any) {
      console.error('Failed to add item:', error);
      toast.error(error?.response?.data?.detail || 'Failed to add item');
    } finally {
      setAddingItem(false);
    }
  };

  const handleInspect = async () => {
    if (!importFile) return;
    setInspecting(true);
    setImportErrors([]);
    try {
      const form = new FormData();
      form.append('file', importFile);
      const response = await axiosInstance.post(
        '/api/v1/engine-room/pricing-items/inspect',
        form,
        { params: { bot_id: botId }, headers: { 'Content-Type': 'multipart/form-data' } }
      );

      const detected: ExcelSheet[] = response.data.sheets;
      setSheets(detected);

      // Seed each column's role from the server's suggestion, then let a
      // previously saved mapping override it — an admin who has already mapped
      // this spreadsheet shape shouldn't have to redo it.
      const saved = response.data.saved_mapping;
      const seeded: Record<string, ColumnDecision> = {};
      for (const sheet of detected) {
        for (const column of sheet.columns) {
          if (seeded[column.name]) continue;
          seeded[column.name] = {
            role: column.suggested_role === 'price_point' ? 'price_point' : 'attribute',
            key: slugify(column.name),
          };
        }
      }
      if (saved) {
        for (const col of saved.attribute_columns || []) {
          if (seeded[col]) seeded[col] = { ...seeded[col], role: 'attribute' };
        }
        for (const [col, key] of Object.entries(saved.price_point_columns || {})) {
          if (seeded[col]) seeded[col] = { role: 'price_point', key: String(key) };
        }
        if (saved.name_column) setNameColumn(saved.name_column);
        if (saved.floor_price_point) setImportFloor(String(saved.floor_price_point));
      } else {
        const firstAttribute = Object.entries(seeded).find(([, d]) => d.role === 'attribute');
        setNameColumn(firstAttribute ? firstAttribute[0] : '');
      }
      setDecisions(seeded);
    } catch (error: any) {
      console.error('Failed to inspect workbook:', error);
      toast.error(error?.response?.data?.detail || 'Could not read that file');
    } finally {
      setInspecting(false);
    }
  };

  const mappedPricePoints = useMemo(
    () =>
      Object.entries(decisions)
        .filter(([, d]) => d.role === 'price_point')
        .map(([, d]) => d.key)
        .filter((k) => k !== ''),
    [decisions]
  );

  const handleImport = async () => {
    if (!importFile) return;
    if (!nameColumn) {
      toast.error('Pick which column holds each row’s name');
      return;
    }
    if (mappedPricePoints.length === 0) {
      toast.error('At least one column must be mapped as a price');
      return;
    }

    const attribute_columns = Object.entries(decisions)
      .filter(([, d]) => d.role === 'attribute')
      .map(([name]) => name);
    const price_point_columns = Object.fromEntries(
      Object.entries(decisions)
        .filter(([, d]) => d.role === 'price_point' && d.key !== '')
        .map(([name, d]) => [name, d.key])
    );

    setImporting(true);
    setImportErrors([]);
    try {
      const form = new FormData();
      form.append('file', importFile);
      form.append(
        'mapping',
        JSON.stringify({
          mapping: {
            name_column: nameColumn,
            attribute_columns,
            price_point_columns,
            floor_price_point: importFloor || null,
          },
          replace_existing: replaceExisting,
        })
      );

      const response = await axiosInstance.post(
        '/api/v1/engine-room/pricing-items/import',
        form,
        { params: { bot_id: botId }, headers: { 'Content-Type': 'multipart/form-data' } }
      );

      setImportErrors(response.data.errors || []);
      toast.success(`Imported ${response.data.items_created} item(s)`);
      if ((response.data.errors || []).length === 0) {
        setShowImport(false);
        setSheets([]);
        setImportFile(null);
      }
      await fetchAll();
    } catch (error: any) {
      console.error('Failed to import:', error);
      toast.error(error?.response?.data?.detail || 'Import failed');
    } finally {
      setImporting(false);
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
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Pricing</h1>
          <p className="mt-1 text-sm text-slate-500">
            {schema.item_count === 0
              ? 'No pricing yet — add an item or import a spreadsheet to define your table.'
              : `${schema.item_count} item(s) across ${schema.price_point_keys.length} price point(s)`}
          </p>
        </div>
        <div className="flex gap-3">
          <button
            onClick={() => setShowImport(true)}
            className="flex items-center px-4 py-2.5 bg-white border border-slate-200 text-slate-700 rounded-xl hover:bg-slate-50 transition-colors"
          >
            <Upload className="w-4 h-4 mr-2" />
            Import spreadsheet
          </button>
          <button
            onClick={openAddItem}
            className="flex items-center px-4 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all"
          >
            <Plus className="w-4 h-4 mr-2" />
            Add item
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex gap-3">
        <div className="relative flex-1">
          <Search className="w-4 h-4 text-slate-400 absolute left-4 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search by name or any attribute"
            className="w-full pl-11 pr-4 py-2.5 bg-white border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
          />
        </div>
        {schema.segments.length > 0 && (
          <select
            value={segmentFilter}
            onChange={(e) => setSegmentFilter(e.target.value)}
            className="px-4 py-2.5 bg-white border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
          >
            <option value="all">All segments</option>
            {schema.segments.map((segment) => (
              <option key={segment} value={segment}>
                {segment}
              </option>
            ))}
          </select>
        )}
      </div>

      {/* Table — columns come from the bot's own schema */}
      <div className="bg-white rounded-2xl shadow-soft border border-slate-100 overflow-hidden">
        {filtered.length === 0 ? (
          <div className="py-16 text-center">
            <DollarSign className="w-10 h-10 text-slate-300 mx-auto mb-3" />
            <p className="text-slate-500">
              {schema.item_count === 0 ? 'Your pricing table is empty.' : 'No items match that search.'}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200">
              <thead className="bg-slate-50">
                <tr>
                  <th className="px-6 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                    Name
                  </th>
                  {schema.segments.length > 0 && (
                    <th className="px-6 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      Segment
                    </th>
                  )}
                  {schema.attribute_keys.map((key) => (
                    <th
                      key={key}
                      className="px-6 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider"
                    >
                      {key.replace(/_/g, ' ')}
                    </th>
                  ))}
                  {schema.price_point_keys.map((key) => (
                    <th
                      key={key}
                      className="px-6 py-3 text-right text-xs font-semibold text-slate-600 uppercase tracking-wider"
                    >
                      {key.replace(/_/g, ' ')}
                    </th>
                  ))}
                  <th className="px-6 py-3"></th>
                </tr>
              </thead>
              <tbody className="bg-white divide-y divide-slate-100">
                {filtered.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-50 transition-colors">
                    <td className="px-6 py-4 text-sm font-medium text-slate-900">{item.name}</td>
                    {schema.segments.length > 0 && (
                      <td className="px-6 py-4 text-sm text-slate-600">{item.segment || '—'}</td>
                    )}
                    {schema.attribute_keys.map((key) => (
                      <td key={key} className="px-6 py-4 text-sm text-slate-600">
                        {item.attributes[key] || '—'}
                      </td>
                    ))}
                    {schema.price_point_keys.map((key) => (
                      <td key={key} className="px-6 py-4 text-sm text-right tabular-nums text-slate-700">
                        {item.price_points[key] !== undefined ? (
                          <span className={item.floor_price_point === key ? 'font-semibold text-slate-900' : ''}>
                            {item.price_points[key].toLocaleString()}
                          </span>
                        ) : (
                          '—'
                        )}
                      </td>
                    ))}
                    <td className="px-6 py-4 text-right">
                      <button
                        onClick={() => handleDelete(item.id)}
                        disabled={deletingId === item.id}
                        className="p-2 text-slate-400 hover:text-red-600 transition-colors disabled:opacity-40"
                        aria-label={`Remove ${item.name}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Add item */}
      {showAddItem && (
        <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-2xl max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between p-6 border-b border-slate-100">
              <h2 className="text-lg font-semibold text-slate-900">Add pricing item</h2>
              <button onClick={() => setShowAddItem(false)} className="text-slate-400 hover:text-slate-600">
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 space-y-5">
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">Name</label>
                <input
                  type="text"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="What is being priced"
                  className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                />
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">
                  Segment <span className="text-slate-400 font-normal">(optional)</span>
                </label>
                <input
                  type="text"
                  value={newSegment}
                  onChange={(e) => setNewSegment(e.target.value)}
                  placeholder="Region, market, plan tier — whatever groups your pricing"
                  className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                  list="segment-options"
                />
                <datalist id="segment-options">
                  {schema.segments.map((s) => (
                    <option key={s} value={s} />
                  ))}
                </datalist>
              </div>

              <div>
                <h3 className="text-sm font-medium text-slate-700 mb-2">Attributes</h3>
                <p className="text-xs text-slate-500 mb-3">
                  How you look this item up. Add whatever your business matches on.
                </p>
                <div className="space-y-2">
                  {Object.keys(newAttributes).map((key) => (
                    <div key={key} className="flex items-center gap-3">
                      <span className="w-44 text-sm text-slate-600 font-mono truncate">{key}</span>
                      <input
                        type="text"
                        value={newAttributes[key]}
                        onChange={(e) => setNewAttributes({ ...newAttributes, [key]: e.target.value })}
                        className="flex-1 px-4 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-primary-500 outline-none transition"
                      />
                      <button
                        onClick={() => {
                          const next = { ...newAttributes };
                          delete next[key];
                          setNewAttributes(next);
                        }}
                        className="p-2 text-slate-400 hover:text-red-600"
                        aria-label={`Remove ${key}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  ))}
                </div>
                <div className="flex gap-2 mt-3">
                  <input
                    type="text"
                    value={extraAttrKey}
                    onChange={(e) => setExtraAttrKey(e.target.value)}
                    placeholder="new attribute name"
                    className="flex-1 px-4 py-2 bg-white border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                  <button
                    onClick={() => {
                      const key = slugify(extraAttrKey);
                      if (!key) return;
                      setNewAttributes({ ...newAttributes, [key]: '' });
                      setExtraAttrKey('');
                    }}
                    className="px-4 py-2 text-sm text-primary-600 hover:text-primary-700"
                  >
                    Add
                  </button>
                </div>
              </div>

              <div>
                <h3 className="text-sm font-medium text-slate-700 mb-2">Price points</h3>
                <p className="text-xs text-slate-500 mb-3">
                  Name your own tiers. One price is enough if you don't negotiate.
                </p>
                <div className="space-y-2">
                  {Object.keys(newPricePoints).map((key) => (
                    <div key={key} className="flex items-center gap-3">
                      <span className="w-44 text-sm text-slate-600 font-mono truncate">{key}</span>
                      <input
                        type="number"
                        value={newPricePoints[key]}
                        onChange={(e) => setNewPricePoints({ ...newPricePoints, [key]: e.target.value })}
                        className="flex-1 px-4 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-primary-500 outline-none transition"
                      />
                      <button
                        onClick={() => {
                          const next = { ...newPricePoints };
                          delete next[key];
                          setNewPricePoints(next);
                          if (newFloor === key) setNewFloor('');
                        }}
                        className="p-2 text-slate-400 hover:text-red-600"
                        aria-label={`Remove ${key}`}
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                  ))}
                </div>
                <div className="flex gap-2 mt-3">
                  <input
                    type="text"
                    value={extraPointKey}
                    onChange={(e) => setExtraPointKey(e.target.value)}
                    placeholder="new price point name"
                    className="flex-1 px-4 py-2 bg-white border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-primary-500 outline-none transition"
                  />
                  <button
                    onClick={() => {
                      const key = slugify(extraPointKey);
                      if (!key) return;
                      setNewPricePoints({ ...newPricePoints, [key]: '' });
                      setExtraPointKey('');
                    }}
                    className="px-4 py-2 text-sm text-primary-600 hover:text-primary-700"
                  >
                    Add
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-2">
                  Floor price point <span className="text-slate-400 font-normal">(optional)</span>
                </label>
                <select
                  value={newFloor}
                  onChange={(e) => setNewFloor(e.target.value)}
                  className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                >
                  <option value="">No floor — never blocks a negotiation</option>
                  {Object.keys(newPricePoints).map((key) => (
                    <option key={key} value={key}>
                      {key}
                    </option>
                  ))}
                </select>
                <p className="text-xs text-slate-500 mt-1.5">
                  The price a negotiation must not go below.
                </p>
              </div>
            </div>

            <div className="flex justify-end gap-3 p-6 border-t border-slate-100">
              <button
                onClick={() => setShowAddItem(false)}
                className="px-5 py-2.5 text-slate-600 hover:text-slate-800 transition-colors"
              >
                Cancel
              </button>
              <button
                onClick={handleAddItem}
                disabled={addingItem}
                className="px-6 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50"
              >
                {addingItem ? 'Adding...' : 'Add item'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Import */}
      {showImport && (
        <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50">
          <div className="bg-white rounded-2xl shadow-xl w-full max-w-3xl max-h-[85vh] overflow-y-auto">
            <div className="flex items-center justify-between p-6 border-b border-slate-100">
              <h2 className="text-lg font-semibold text-slate-900">Import pricing spreadsheet</h2>
              <button
                onClick={() => {
                  setShowImport(false);
                  setSheets([]);
                  setImportFile(null);
                  setImportErrors([]);
                }}
                className="text-slate-400 hover:text-slate-600"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 space-y-5">
              {sheets.length === 0 ? (
                <>
                  <p className="text-sm text-slate-600">
                    Any spreadsheet works — .xlsx, .xls or .csv, even with a title row
                    above the headers. Sheet and column names are yours: each sheet
                    becomes a segment, and you'll say which columns are prices and which
                    are attributes in the next step.
                  </p>

                  {/* The import is rejected without a name column and at least one
                      price column. Both were enforced silently until the mapping
                      step, which meant uploading a file with no prices only failed
                      after the admin had done all the mapping work. */}
                  <div className="bg-blue-50 border border-blue-200 rounded-xl p-4 text-sm">
                    <p className="font-medium text-blue-900">Your file needs two things</p>
                    <ul className="mt-1.5 space-y-1 text-blue-800 list-disc list-inside">
                      <li>
                        <strong>At least one price column</strong> — a column of numbers
                        (list price, floor, discounted rate…). Without one there is
                        nothing to quote, and the import can't run.
                      </li>
                      <li>
                        <strong>A name column</strong> — what each row is called, e.g.
                        the task, product or vehicle.
                      </li>
                    </ul>
                    <p className="mt-2 text-blue-800">
                      Everything else is optional and becomes a searchable attribute.
                      Add more than one price column if you negotiate through tiers.
                    </p>
                  </div>
                  <input
                    type="file"
                    accept=".xlsx,.xls,.csv"
                    onChange={(e) => setImportFile(e.target.files?.[0] || null)}
                    className="w-full px-4 py-3 bg-slate-50 border border-dashed border-slate-300 rounded-xl text-sm"
                  />
                  <div className="flex justify-end">
                    <button
                      onClick={handleInspect}
                      disabled={!importFile || inspecting}
                      className="px-6 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50"
                    >
                      {inspecting ? 'Reading...' : 'Read file'}
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <div className="text-sm text-slate-600">
                    Found {sheets.length} sheet(s):{' '}
                    {sheets.map((s) => `${s.sheet_name} (${s.row_count} rows)`).join(', ')}
                  </div>

                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-2">
                      Which column holds each row's name?
                    </label>
                    <select
                      value={nameColumn}
                      onChange={(e) => setNameColumn(e.target.value)}
                      className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                    >
                      <option value="">Select a column...</option>
                      {Object.keys(decisions).map((column) => (
                        <option key={column} value={column}>
                          {column}
                        </option>
                      ))}
                    </select>
                  </div>

                  {/* Live status of the two hard requirements, so a file that
                      can't be imported says so here rather than on submit. */}
                  <div
                    className={`rounded-xl p-3 text-sm border ${
                      mappedPricePoints.length === 0
                        ? 'bg-amber-50 border-amber-200 text-amber-900'
                        : 'bg-emerald-50 border-emerald-200 text-emerald-800'
                    }`}
                  >
                    {mappedPricePoints.length === 0 ? (
                      <>
                        <strong>At least one column must be marked as a price.</strong>{' '}
                        Set any column of numbers to “Price” below — without one there is
                        nothing to quote and the import can't run.
                      </>
                    ) : (
                      <>
                        {mappedPricePoints.length} price column
                        {mappedPricePoints.length === 1 ? '' : 's'} mapped
                        {mappedPricePoints.length === 1 && ' — add more if you negotiate through tiers'}
                      </>
                    )}
                  </div>

                  <div>
                    <h3 className="text-sm font-medium text-slate-700 mb-3">Map the columns</h3>
                    <div className="space-y-2">
                      {Object.entries(decisions).map(([column, decision]) => (
                        <div key={column} className="flex items-center gap-3">
                          <span className="w-48 text-sm text-slate-700 truncate" title={column}>
                            {column}
                          </span>
                          <select
                            value={decision.role}
                            onChange={(e) =>
                              setDecisions({
                                ...decisions,
                                [column]: { ...decision, role: e.target.value as ColumnRole },
                              })
                            }
                            className="px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm focus:ring-2 focus:ring-primary-500 outline-none"
                          >
                            <option value="attribute">Attribute</option>
                            <option value="price_point">Price</option>
                            <option value="ignore">Ignore</option>
                          </select>
                          {decision.role === 'price_point' && (
                            <input
                              type="text"
                              value={decision.key}
                              onChange={(e) =>
                                setDecisions({
                                  ...decisions,
                                  [column]: { ...decision, key: e.target.value },
                                })
                              }
                              placeholder="price point name"
                              className="flex-1 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-sm font-mono focus:ring-2 focus:ring-primary-500 outline-none"
                            />
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="block text-sm font-medium text-slate-700 mb-2">
                      Floor price point <span className="text-slate-400 font-normal">(optional)</span>
                    </label>
                    <select
                      value={importFloor}
                      onChange={(e) => setImportFloor(e.target.value)}
                      className="w-full px-4 py-2.5 bg-slate-50 border border-slate-200 rounded-xl focus:ring-2 focus:ring-primary-500 outline-none transition"
                    >
                      <option value="">No floor</option>
                      {mappedPricePoints.map((key) => (
                        <option key={key} value={key}>
                          {key}
                        </option>
                      ))}
                    </select>
                  </div>

                  <label className="flex items-center gap-2.5 text-sm text-slate-700">
                    <input
                      type="checkbox"
                      checked={replaceExisting}
                      onChange={(e) => setReplaceExisting(e.target.checked)}
                      className="rounded border-slate-300"
                    />
                    Replace the current table (existing items are deactivated, not deleted)
                  </label>

                  {importErrors.length > 0 && (
                    <div className="bg-amber-50 border border-amber-200 rounded-xl p-4">
                      <p className="text-sm font-medium text-amber-900 mb-2">
                        Imported with {importErrors.length} warning(s):
                      </p>
                      <ul className="text-xs text-amber-800 space-y-1 max-h-32 overflow-y-auto">
                        {importErrors.map((error, i) => (
                          <li key={i}>{error}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  <div className="flex justify-end gap-3">
                    <button
                      onClick={() => {
                        setSheets([]);
                        setImportErrors([]);
                      }}
                      className="px-5 py-2.5 text-slate-600 hover:text-slate-800 transition-colors"
                    >
                      Back
                    </button>
                    <button
                      onClick={handleImport}
                      disabled={importing || mappedPricePoints.length === 0 || !nameColumn}
                      title={
                        mappedPricePoints.length === 0
                          ? 'Mark at least one column as a price first'
                          : !nameColumn
                          ? 'Pick which column holds each row’s name'
                          : undefined
                      }
                      className="flex items-center px-6 py-2.5 bg-gradient-brand text-white rounded-xl shadow-soft hover:brightness-110 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                      <Check className="w-4 h-4 mr-2" />
                      {importing ? 'Importing...' : 'Import'}
                    </button>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
