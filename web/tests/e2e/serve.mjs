// Stands in for `tailscale serve`: adds the owner header to every request. Playwright's own
// header setting does not reach the service worker's script request.
import { createServer, request } from 'node:http'

const [port, target, owner] = process.argv.slice(2)

createServer((incoming, outgoing) => {
  const headers = { ...incoming.headers, 'tailscale-user-login': owner }
  const upstream = request(
    { host: '127.0.0.1', port: target, method: incoming.method, path: incoming.url, headers },
    (response) => {
      outgoing.writeHead(response.statusCode, response.headers)
      response.pipe(outgoing)
    },
  )
  upstream.on('error', () => outgoing.writeHead(502).end())
  incoming.pipe(upstream)
}).listen(Number(port), '127.0.0.1')
