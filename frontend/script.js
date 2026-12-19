const menu = document.querySelector('.menu-toggle');
menu.addEventListener('click', () => { const open = menu.getAttribute('aria-expanded') !== 'true'; menu.setAttribute('aria-expanded', String(open)); document.querySelector('.nav-links').classList.toggle('open', open); });
document.querySelectorAll('.nav-links a').forEach((link) => link.addEventListener('click', () => { menu.setAttribute('aria-expanded', 'false'); document.querySelector('.nav-links').classList.remove('open'); }));

const el = id => document.getElementById(id);
const number = value => value == null || !Number.isFinite(value) ? '—' : value.toLocaleString(undefined, { maximumFractionDigits: 2 });
const timestamp = value => new Date(value).toLocaleString(undefined, { timeZone: 'UTC', dateStyle: 'medium', timeStyle: 'short' }) + ' UTC';
function clearValues() {
  el('usage').textContent = '—'; el('projected').textContent = '—'; el('bill').textContent = 'Estimated bill: —';
  el('progress').style.width = '0%'; el('projection-note').textContent = 'Waiting for projection';
  el('appliances').replaceChildren(); el('appliances').textContent = 'No appliance estimates available.';
  el('alert-title').textContent = 'No alert available.'; el('alert-text').textContent = 'Alerts appear here when the slab engine publishes them.';
  el('alert-time').textContent = 'Alerts are historical events, not necessarily the current warning state.';
}
async function refresh() {
  try {
    const response = await fetch('/api/dashboard', { cache: 'no-store' });
    if (!response.ok) throw new Error('unavailable');
    const data = await response.json();
    if (data.empty) { clearValues(); el('data-status').textContent = 'NO READINGS'; el('reading-time').textContent = `No projection found for ${data.house}.`; el('data-note').textContent = 'Start the real-data replay and slab engine, then refresh.'; return; }
    el('data-status').textContent = 'CONNECTED';
    el('reading-time').textContent = `${data.house.toUpperCase()} · Reading time: ${timestamp(data.timestamp)}`;
    el('usage').textContent = number(data.mtd_kwh); el('projected').textContent = number(data.projected_kwh);
    el('bill').textContent = `Estimated bill: ${data.bill_pkr == null ? '—' : 'PKR ' + number(data.bill_pkr)}`;
    el('progress').style.width = `${Math.max(0, Math.min(100, (data.mtd_kwh || 0) / 200 * 100))}%`;
    el('projection-note').textContent = data.cross_date ? `Estimated crossing: ${data.cross_date}` : 'Based on readings received so far';
    const container = el('appliances'); container.replaceChildren();
    const appliances = data.appliances.sort((a, b) => b.kwh - a.kwh); const max = Math.max(...appliances.map(x => x.kwh), 1);
    if (!appliances.length) container.textContent = 'No appliance estimates available.';
    for (const appliance of appliances) {
      const row = document.createElement('div'); row.className = 'appliance';
      const heading = document.createElement('div'); const name = document.createElement('span'); const value = document.createElement('strong');
      name.textContent = appliance.name.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase()); value.textContent = `${number(appliance.kwh)} kWh`;
      heading.append(name, value); const bar = document.createElement('div'); bar.className = 'bar'; const fill = document.createElement('i'); fill.style.width = `${Math.max(0, appliance.kwh / max * 100)}%`; bar.append(fill); row.append(heading, bar); container.append(row);
    }
    el('alert-title').textContent = data.last_alert ? 'Latest warning received' : 'No alert recorded this month.';
    el('alert-text').textContent = data.last_alert?.message || 'The slab engine has not published an alert for this period.';
    el('alert-time').textContent = data.last_alert ? `Recorded ${timestamp(data.last_alert.time)}. This is a past event, not necessarily the current state.` : 'Alerts are historical events, not necessarily the current warning state.';
    el('data-note').textContent = 'Updates every 15 seconds. Timestamps may represent accelerated historical replay. Appliance energy and bills are estimates.';
  } catch (_) {
    clearValues(); el('data-status').textContent = 'DISCONNECTED'; el('reading-time').textContent = 'Could not load household readings.';
    el('data-note').textContent = 'Check the dashboard API and InfluxDB connection, then try Refresh data.';
  }
}
el('refresh').addEventListener('click', refresh);
refresh(); setInterval(refresh, 15000);
