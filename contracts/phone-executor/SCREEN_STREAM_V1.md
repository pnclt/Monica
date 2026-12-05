# Owner live-screen extension

This optional extension uses the existing RSA v2 signed device WebSocket. It does
not add business command names to the frozen executor v1 baseline. Older phones
must be upgraded; presence of boolean `permissions.screen_stream` advertises the
extension. In 0.8.2 its value indicates usable accessibility capture; optional
`screen_stream_mode` reports `accessibility`, `media_projection` or `unavailable`,
while `screen_stream_active` separately reports whether capture is running.
Older versions only advertise a usable MediaProjection grant in this value.

The authenticated console owner requests an exclusive normal UI lease for one
allowed foreground package. The Relay first executes an ordinary capture to
establish that lease on the native Dispatcher, then sends this signed payload:

```json
{"type":"screen_start","protocol":"monica.executor.v1","stream_id":"UUID","session_id":"LEASE_UUID","fence":1,"expires_at_ms":0,"target_package":"APP_PACKAGE","max_width":720,"fps":8,"quality":65}
```

The phone validates the established lease, binding, fence, expiry, target and
local permissions. Repeating the same stream ID may extend the same session's
expiry after a normal signed `lease_updated`, without requesting another grant.
The default SDK30+ path uses the already enabled accessibility screenshot API,
one request at a time with at least 600ms spacing. Commands have priority and
invalidate older stream callbacks. It requires no MediaProjection dialog or
additional foreground service. Local accessibility, scope and lock checks remain.

MediaProjection is an explicit advanced option selected on the phone. That path,
and old phones, may return `permission_required`/`screen_permission_required`.
Each new advanced projection requires the OS consent; no remote grant or token
reuse bypass is possible. Ordinary reconnection uses accessibility capture.

Once ready, each independently signed `screen_frame` has `stream_id`, increasing
integer `seq`, server-adjusted `captured_at_ms`, JPEG `width/height`, full current
display `source_width/source_height`, `package`, `format:"jpeg"`, and `data_b64`.
Images are already in the current display orientation. The image queue keeps
only the latest frame and gives control/receipt traffic priority. Decoded JSON
is bounded below 1 MiB, and the Relay also bounds encoded image size, dimensions,
age and sequence. Signing binds the existing channel ID, identity, nonce and time.
Frames for an old generation or stream are discarded. Relay memory keeps one
latest frame per session, with no video archive.

`screen_status` contains `stream_id`, `status` (`ready`, `permission_required`,
`stopped`, `failed`) and a bounded code. `screen_stop` contains `stream_id`.
Loss of connection, a closed/expired lease, pause, revoked permission, lock screen,
or disallowed foreground window stops transmission and releases active capture
resources. These events do not erase saved pairing or Agent authorization.
Ordinary capture can restart within a new authorized lease without another OS
projection prompt; a new advanced projection needs fresh local consent.

The console APIs are cookie-authenticated under `/api/console`; mutations require
the exact Origin and session CSRF token:

| Route | Meaning |
|---|---|
| POST `/devices/{id}/remote-sessions` | `{target_package}` → exclusive session |
| GET `/remote-sessions/{id}` | Validated session/stream status and frame metadata |
| GET `/remote-sessions/{id}/frame` | Latest JPEG, or 204 while waiting |
| POST `/remote-sessions/{id}/renew` | Empty object; renew same lease and stream |
| DELETE `/remote-sessions/{id}` | Stop stream and release lease |
| POST `/remote-sessions/{id}/input` | `{input_id,name,parameters,frame_seq}` |

JPEG response headers include `X-Monica-Frame-Seq`, `X-Monica-Captured-At`,
`X-Monica-Width/Height`, `X-Monica-Source-Width/Height` and rotation (zero if absent).
Input supports ordinary `tap`, `swipe`, `back`, `input_text`. Coordinates are
normalized to the actual displayed image, not CSS letterboxing. It requires a
recent displayed sequence, a fresh native capture, matching display dimensions,
and the existing native preconditions and frame-continuity guards. The server
persists each input ID before phone work; duplicates query the original command,
and ambiguous outcomes never cause automatic resubmission. An intermediate
capture receipt cannot be returned as a successful input receipt.

This is an accessibility/JPEG remote-control implementation with optional
MediaProjection, not scrcpy's ADB
server/H.264 wire protocol. Audio and protected-screen capture are not provided.
Public HTTP/WS remains plaintext by explicit owner choice; RSA is authentication
and integrity protection, not encryption of screen or console content.
