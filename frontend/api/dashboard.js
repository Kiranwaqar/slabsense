// Server-side only: the InfluxDB token must never be sent to the browser.
function parseCSV(text) {
  const rows = []; let row = [], cell = '', quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) { if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') quoted = false; else cell += c; }
    else if (c === '"') quoted = true;
    else if (c === ',') { row.push(cell); cell = ''; }
    else if (c === '\n') { row.push(cell.replace(/\r$/, '')); rows.push(row); row = []; cell = ''; }
    else cell += c;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  let headers; const result = [];
  for (const fields of rows) {
    if (fields[0]?.startsWith('#') || fields.every(x => !x)) continue;
    if (fields.includes('_value')) { headers = fields; continue; }
    if (headers && fields.length === headers.length) result.push(Object.fromEntries(headers.map((key, i) => [key, fields[i]])));
  }
  return result;
}

async function query(flux) {
  const { INFLUX_URL, INFLUX_TOKEN, INFLUX_ORG = 'slabsense' } = process.env;
  if (!INFLUX_URL || !INFLUX_TOKEN) throw new Error('not_configured');
  const response = await fetch(`${INFLUX_URL.replace(/\/$/, '')}/api/v2/query?org=${encodeURIComponent(INFLUX_ORG)}`, {
    method: 'POST', headers: { Authorization: `Token ${INFLUX_TOKEN}`, 'Content-Type': 'application/json', Accept: 'text/csv' },
    body: JSON.stringify({ query: flux, type: 'flux' }), signal: AbortSignal.timeout(10000)
  });
  if (!response.ok) throw new Error('database_unavailable');
  return parseCSV(await response.text());
}

async function loadDashboard() {
  const bucket = process.env.INFLUX_BUCKET || 'slabsense';
  const house = process.env.SLABSENSE_HOUSE || 'h01';
  if (!/^h\d{2,3}$/.test(house)) throw new Error('not_configured');
  const from = `from(bucket: ${JSON.stringify(bucket)})`;
  const latest = await query(`${from} |> range(start: 1970-01-01T00:00:00Z, stop: 2100-01-01T00:00:00Z) |> filter(fn: (r) => r.house == ${JSON.stringify(house)} and r._measurement == "projection") |> last()`);
  const projection = Object.fromEntries(latest.map(r => [r._field, r._value]));
  const time = latest.find(r => r._field === 'mtd_kwh')?._time;
  if (!time || !Number.isFinite(Date.parse(time))) return { house, empty: true };
  const date = new Date(time);
  const monthStart = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), 1)).toISOString();
  // Include the summary window ending at the projection timestamp.
  const stop = new Date(date.getTime() + 1).toISOString();
  const base = `${from} |> range(start: ${monthStart}, stop: ${stop}) |> filter(fn: (r) => r.house == ${JSON.stringify(house)})`;
  const [energyRows, alertRows] = await Promise.all([
    query(`${base} |> filter(fn: (r) => r._measurement == "appliance_energy" and r._field == "kwh") |> group(columns: ["appliance"]) |> sum()`),
    query(`${base} |> filter(fn: (r) => r._measurement == "alert" and r._field == "message") |> group() |> sort(columns: ["_time"], desc: true) |> limit(n: 1)`)
  ]);
  const number = key => projection[key] === undefined ? null : Number(projection[key]);
  return { house, timestamp: time, mtd_kwh: number('mtd_kwh'), projected_kwh: number('projected_kwh'), bill_pkr: number('est_bill_pkr'), cross_date: projection.cross_date || null,
    appliances: energyRows.map(r => ({ name: r.appliance, kwh: Number(r._value) })).filter(r => r.name && Number.isFinite(r.kwh)),
    last_alert: alertRows.length ? { message: alertRows[0]._value, time: alertRows[0]._time, level: alertRows[0].level } : null };
}

module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  if (req.method !== 'GET') { res.statusCode = 405; res.end(JSON.stringify({ error: 'method_not_allowed' })); return; }
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  try { res.statusCode = 200; res.end(JSON.stringify(await loadDashboard())); }
  catch (error) { console.error('Dashboard data unavailable:', error.message); res.statusCode = 503; res.end(JSON.stringify({ error: error.message === 'not_configured' ? 'not_configured' : 'database_unavailable' })); }
};
module.exports.parseCSV = parseCSV;
