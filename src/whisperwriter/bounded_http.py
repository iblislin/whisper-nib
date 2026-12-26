# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One small request to a server that the user named, whose answer cannot fill the memory (#395).

`httpx.get()` reads an answer to its end, however long it is, and unpacks it: 304 bytes of gzip in gzip took
136 MB. Here the answer is asked for unpacked, a packed one is refused, and the reading ends at `limit`
bytes or after `whole_s` seconds; httpx's own limits are for each step only.

No redirect is followed, whatever the client is set to: such a request may carry a key. The body is read for a
200 alone; of any other answer only the status and the headers count.
"""
import json
import time
from typing import NamedTuple, Optional

import httpx

TOO_LARGE, TOO_SLOW, PACKED = 'too large', 'too slow', 'packed'

_clock = time.monotonic


class Reply(NamedTuple):
    status: int
    headers: httpx.Headers
    data: Optional[bytes]           # None: not a 200, or refused
    refused: Optional[str] = None   # why a 200 was not read: TOO_LARGE, TOO_SLOW or PACKED

    def json(self):
        """The parsed body; None when there is none or it is not JSON."""
        if self.data is None:
            return None
        try:
            return json.loads(self.data)
        except (ValueError, RecursionError):
            return None


def request(http, method, url, *, limit, whole_s, headers=None, **more):
    """`method url` through the httpx.Client `http`, as a Reply. Raises what httpx raises. `limit`: the most
    bytes of a body (0 when only the status counts). `more` goes to httpx (`data`, `timeout`)."""
    started, data = _clock(), bytearray()
    with http.stream(method, url, headers={**(headers or {}), 'Accept-Encoding': 'identity'},
                     follow_redirects=False, **more) as response:
        def refused(why):
            return Reply(response.status_code, response.headers, None, why)

        if response.status_code != 200:
            return refused(None)
        if response.headers.get('content-encoding', 'identity').strip().lower() != 'identity':
            return refused(PACKED)
        # one that has its content already comes from no network (httpx.MockTransport, in the tests)
        for chunk in [response.content] if response.is_stream_consumed else response.iter_raw():
            if len(data) + len(chunk) > limit:
                return refused(TOO_LARGE)
            if _clock() - started > whole_s:
                return refused(TOO_SLOW)
            data += chunk
        return Reply(200, response.headers, bytes(data))
