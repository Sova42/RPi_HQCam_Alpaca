"""Discovery: odpověď {"AlpacaPort": port} na alpacadiscovery1, ignorování jiných dat."""
import json
import socket
import unittest

from server.discovery import DiscoveryResponder


class DiscoveryTest(unittest.TestCase):
    def test_reply(self):
        d = DiscoveryResponder(11111, bind="127.0.0.1", port=0).start()
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(2)
            s.sendto(b"nesmysl", ("127.0.0.1", d.port))
            s.sendto(b"alpacadiscovery1", ("127.0.0.1", d.port))
            data, _ = s.recvfrom(1024)
            self.assertEqual(json.loads(data), {"AlpacaPort": 11111})
            s.settimeout(0.3)
            with self.assertRaises(socket.timeout):
                s.recvfrom(1024)   # na "nesmysl" se neodpovídá
        finally:
            d.close()


if __name__ == "__main__":
    unittest.main()
