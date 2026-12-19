// Local preview server. For Vercel, api/dashboard.js is used as a serverless function.
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const handler = require('./api/dashboard');
const files = { '/': ['index.html', 'text/html'], '/styles.css': ['styles.css', 'text/css'], '/script.js': ['script.js', 'text/javascript'] };
http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost');
  if (url.pathname === '/api/dashboard') return handler(req, res);
  const item = files[url.pathname];
  if (!item || req.method !== 'GET') { res.writeHead(404); res.end('Not found'); return; }
  res.writeHead(200, { 'Content-Type': `${item[1]}; charset=utf-8` });
  fs.createReadStream(path.join(__dirname, item[0])).pipe(res);
}).listen(Number(process.env.PORT || 3001), process.env.HOST || '127.0.0.1', () => console.log(`SlabSense frontend: http://localhost:${process.env.PORT || 3001}`));
