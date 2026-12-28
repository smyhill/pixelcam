from ipaddress import IPv4Address
from socketserver import ThreadingMixIn
import ssl
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application


class DeviceServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True

    def get_request(self):
        socket, address = super().get_request()
        socket.settimeout(15)
        return socket, address

    def process_request_thread(self, socket, address):
        try:
            socket = self.tls.wrap_socket(socket, server_side=True)
        except OSError:
            self.shutdown_request(socket)
        else:
            super().process_request_thread(socket, address)


class QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):
        # Never log request lines or credential-bearing headers.
        pass


class Command(BaseCommand):
    help = "Serve only the device API over HTTPS on a specified local IPv4 address."

    def add_arguments(self, parser):
        parser.add_argument("--host", required=True, type=IPv4Address)
        parser.add_argument("--port", type=int, default=8443)
        parser.add_argument("--cert", required=True)
        parser.add_argument("--key", required=True)

    def handle(self, *args, **options):
        address = options["host"]
        if not address.is_private or address.is_unspecified or address.is_multicast:
            raise CommandError("Bind to a specific private or loopback IPv4 address.")
        host, port = str(address), options["port"]
        app = get_wsgi_application()

        def api_only(environ, start_response):
            if (not environ["PATH_INFO"].startswith("/api/v1/")
                    or environ.get("HTTP_HOST") != f"{host}:{port}"):
                start_response("404 Not Found", [("Content-Type", "application/json")])
                return [b'{"error":"not_found"}']
            environ["wsgi.url_scheme"] = "https"
            environ["HTTP_HOST"] = "127.0.0.1"
            return app(environ, start_response)

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(options["cert"], options["key"])
        with make_server(host, port, api_only, DeviceServer, QuietHandler) as server:
            server.tls = context
            self.stdout.write(f"PixelCam device API listening on https://{host}:{port}/")
            server.serve_forever()
