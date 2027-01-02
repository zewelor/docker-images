# LedFx with Philips Ambilight

This image builds the upstream LedFx release and adds a native `philips_ambilight` device.
The dashboard and backend still use the same release tag. The two local Python modules
are copied into the source tree before packaging. No separate UDP bridge is needed.

## Local verification

From this directory run `just` and then `./smoke-test.sh ledfx`. The smoke test checks
the installed driver's registration, frame delivery and shutdown with fake TV responses.
It also runs on image upgrades. Check compatibility with the new device API if a Renovate
build fails. Publishing a new image does not change a deployment pinned to an older digest.

## Connect an already paired TV

The target is a single-layer Philips Android TV with JointSPACE v6 on TCP 1926.
Only use this on a trusted LAN. The TV uses a self-signed certificate and the client
does not authenticate that certificate. Restrict outbound access to the intended TV.

1. Pair once outside LedFx. Use the existing pairing file from `ledfx_ambilight.py`.
   Prepare a JSON object containing only the intended TV. The key must match the
   address entered in LedFx. The value is the two-element array of device ID and
   pairing key. Keep the file outside the build context and out of Git.
2. Mount it read-only at `/run/secrets/ledfx_ambilight.json` with read access for UID
   65532. The image does not include credentials. No pairing file is needed to run
   LedFx with other devices.
3. With the TV on and Ambilight in its normal internal mode, add **Philips Ambilight**
   by address. Alternatively, POST the following body to the authenticated
   `/api/v2/devices` route, replacing the example address with the pairing file key.

   ```json
   {"type":"philips_ambilight","config":{"name":"Living room TV","ip_address":"tv.example"}}
   ```

4. Verify the reported pixel count and the default 24 FPS. Use the returned
   `own_virtual_id` for effects. The zone order runs clockwise from bottom left.
   Stop the effect and verify the original Ambilight power state before leaving it running.

While LedFx controls Ambilight, the driver turns off just the TV panel using
JointSPACE `screenstate`. Global pause restores the picture even if LedFx keeps
sending black frames. Resume blanks it again. Releasing the TV or shutting down
LedFx restores the picture only if the driver blanked it. A panel that was already
off stays off. TVs without `screenstate` support can still stream Ambilight.

If the TV stops responding during pause, LedFx retries restoring the picture
with increasing delays. After a connection loss, the same LedFx device remembers
a pending restore for the same hostname and IP address until it succeeds or
LedFx restarts. A rejected blanking request does not trigger a restore.

The driver reads the pairing on connection. After replacing a rejected key,
restart LedFx to clear a persistent connection error. It leaves standby and
non-internal modes alone when starting. A lost connection during shutdown or a forced
termination can prevent restoration. Use the TV remote to turn the panel back on
if needed, return to the normal Ambilight style and restore the previous power
setting before reconnecting.
