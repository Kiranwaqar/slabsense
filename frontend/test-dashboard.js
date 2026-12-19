const assert = require('node:assert/strict');
const test = require('node:test');
const handler = require('./api/dashboard');

test('reads projection, monthly appliance totals and latest alert without exposing the token', async () => {
  process.env.INFLUX_URL = 'http://example.invalid'; process.env.INFLUX_TOKEN = 'secret';
  const replies = [
    ',result,table,_time,_field,_value\n,,0,2026-07-03T12:00:00Z,mtd_kwh,25\n,,1,2026-07-03T12:00:00Z,projected_kwh,250\n,,2,2026-07-03T12:00:00Z,est_bill_pkr,9000\n',
    ',result,table,appliance,_value\n,,0,ac,12.5\n,,1,water_pump,2\n',
    ',result,table,_time,_field,_value,level\n,,0,2026-07-03T10:00:00Z,message,"Usage high, check AC",warn\n'
  ];
  const queries = [];
  global.fetch = async (_url, options) => { assert.equal(options.headers.Authorization, 'Token secret'); queries.push(JSON.parse(options.body).query); return { ok: true, text: async () => replies.shift() }; };
  const res = { setHeader() {}, end(value) { this.body = JSON.parse(value); } };
  await handler({ method: 'GET' }, res);
  assert.equal(res.statusCode, 200); assert.equal(res.body.mtd_kwh, 25); assert.equal(res.body.appliances[0].kwh, 12.5);
  assert.equal(res.body.last_alert.message, 'Usage high, check AC'); assert.ok(queries[1].includes('2026-07-01T00:00:00.000Z'));
  assert.ok(!JSON.stringify(res.body).includes('secret'));
});
