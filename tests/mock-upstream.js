const fs = require('fs');
const http = require('http');
const net = require('net');
const tls = require('tls');

const proxyPort = Number(process.env.MOCK_PROXY_PORT || 18443);
const targetPort = Number(process.env.MOCK_TARGET_PORT || 18082);
const cert = fs.readFileSync(process.env.MOCK_CERT);
const key = fs.readFileSync(process.env.MOCK_KEY);

const target = http.createServer((req, res) => {
  res.writeHead(200, { 'Content-Type': 'text/plain' });
  res.end('free-home-line-e2e-ok\n');
});

const proxy = tls.createServer({ cert, key }, (client) => {
  let buffer = Buffer.alloc(0);
  client.on('data', function onData(chunk) {
    buffer = Buffer.concat([buffer, chunk]);
    const end = buffer.indexOf('\r\n\r\n');
    if (end === -1) return;
    client.removeListener('data', onData);
    const head = buffer.subarray(0, end).toString('latin1');
    const match = head.match(/^CONNECT ([^:\s]+):(\d+) HTTP\/1\.[01]/);
    if (!match) {
      client.end('HTTP/1.1 405 Method Not Allowed\r\n\r\n');
      return;
    }
    const upstream = net.connect(Number(match[2]), match[1], () => {
      client.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      const rest = buffer.subarray(end + 4);
      if (rest.length) upstream.write(rest);
      client.pipe(upstream);
      upstream.pipe(client);
    });
    upstream.on('error', () => client.destroy());
    client.on('error', () => upstream.destroy());
  });
});

target.listen(targetPort, '127.0.0.1', () => {
  proxy.listen(proxyPort, '127.0.0.1', () => {
    console.log(`mock target=${targetPort} proxy=${proxyPort}`);
  });
});
