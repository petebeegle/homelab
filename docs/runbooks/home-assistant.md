---
status: current
scope:
  - home-assistant
  - authentik
  - sso
last_verified: 2026-11-28
---

# Home Assistant

Home Assistant runs as a declarative Kubernetes app from the `ghcr.io/home-assistant/home-assistant` image pinned in `kubernetes/apps/home-assistant/base/deployment.yaml`. Its writable `/config` directory is backed by the `home-assistant-config` PVC on `nfs-csi-storage`; Git-owned YAML files are mounted over the runtime config files from ConfigMaps. Do not commit runtime `.storage` state.

UI-managed automations live at `/config/automations.yaml` on the
`home-assistant-config` PVC. Keep `automation: !include automations.yaml` in
`configuration.yaml`, but do not mount `automations.yaml` from a ConfigMap or
mark it read-only. Home Assistant saves UI edits by atomically replacing that
file, so a ConfigMap `subPath` mount causes 500 errors when the UI saves
automations. Fresh PVCs are seeded with an empty `[]` file by the pod init
container only when `/config/automations.yaml` is missing.

Home Information is GitOps-owned under the `homeassistant:` key in
`configuration.yaml`, so the Home Assistant UI intentionally renders those
fields read-only. Public regional defaults live directly in the ConfigMap:
`country: US`, `time_zone: America/New_York`, `currency: USD`, and
`unit_system: us_customary`. Exact home latitude, longitude, and elevation are
loaded through `!secret` references from `/config/secrets.yaml`, which is
mounted from the `home-assistant-secrets-onepassword` Secret. Update those location
values in field `secrets.yaml` of the 1Password item
`k8s--home-assistant--home-assistant-secrets` in vault `cluster production`; the
operator syncs it within an hour (see `onepassword-operator.md` for an urgent refresh).

The production app uses Authentik OIDC through `christiaangoossens/hass-oidc-auth` pinned to `v1.1.1`, installed by the pod init container into `/config/custom_components/auth_oidc`. The Authentik blueprint creates `Home Assistant Users`, `Home Assistant Admins`, the public `home-assistant` OAuth2/OIDC provider, and the strict redirect URI `https://homeassistant.${cluster_domain}/auth/oidc/callback`.

`auth_oidc` is configured in `configuration.yaml` with `default_redirect: true` and `force_https: true`. The native `homeassistant` auth provider stays enabled as a recovery login. To use that fallback while default redirect is enabled, open `https://homeassistant.${cluster_domain}/?skip_oidc_redirect=true`.

The GitOps config seeds `/config/.storage/onboarding` with the Home Assistant onboarding steps marked complete so fresh PVCs do not expose `/onboarding.html`. No local Home Assistant credential is created by GitOps; the native `homeassistant` provider remains a recovery path only after an owner creates a local user or password later. With onboarding complete and `auth_oidc` default redirect enabled, the first OIDC-created user should become owner automatically through Home Assistant's empty-user ownership behavior.

Home Assistant is exposed on the LAN and WireGuard service plane through `gateway/internal` and `gateway/external` on `https-gateway`. It is intentionally not added to Cloudflare Tunnel or the public Gateway.

The development branch profile deploys the same container, onboarding storage seed, storage, service, and route shape without the OIDC custom component or Authentik config because the development cluster does not run Authentik. Branch smoke proves the workload, PVC, Service, HTTPRoute, and local Home Assistant shell only; it should not accept first-run onboarding as healthy.

Initial device onboarding remains UI-driven. Pair Elgato, UniFi, and similar integrations through the Home Assistant UI first; add Git-owned packages, scripts, and scenes after entity IDs are known. Keep UI-managed automations on the PVC at `/config/automations.yaml`; only reintroduce automations to Git through an intentional follow-up that changes ownership back to code.

Elgato Light is a runtime config-flow integration, not a declarative Git-owned
integration. Power on each Elgato light and confirm it is on the same LAN that
the Home Assistant pod can reach. In Home Assistant, open
`Settings > Devices & services` and accept any discovered `Elgato Light`
integration. Discovery uses zeroconf/mDNS through `default_config`; if a light is
not discovered, add `Elgato Light` manually and enter the device hostname or IP
address.

After pairing, confirm the generated entities before adding Git-owned controls.
Each device should expose a primary `light.*` entity. Depending on the model,
Home Assistant may also expose identify or restart buttons, a battery sensor, or
a studio-mode switch. Record the device name, hostname or IP, entity IDs,
supported features, room, and intended use in the implementation notes for the
follow-up change.

Home Assistant stores the Elgato config entry and generated device/entity
registry state under `/config/.storage` on the `home-assistant-config` PVC. Do
not commit Elgato `.storage` files, `config_entries`, device credentials, access
tokens, generated registries, or placeholder YAML. Once real entity IDs exist,
add Git-owned Elgato controls as scenes, scripts, or package YAML in
`config/scenes.yaml`, `config/scripts.yaml`, or `config/packages/code_first.yaml`.
Leave UI-managed automations on the PVC at `/config/automations.yaml` unless an
implementation intentionally moves a specific automation back to Git ownership.
The desk Elgatos' automatic brightness is described in
[Desk face light](#desk-face-light).

Philips Hue V2 is a runtime config-flow integration, not a declarative Git-owned integration. Pair the Hue bridge through the Home Assistant UI while the bridge link button is available; Home Assistant stores the resulting config entry and tokens under `/config/.storage` on the `home-assistant-config` PVC. Do not commit Hue `.storage` files, `config_entries`, bridge credentials, access or refresh tokens, or fake integration YAML. Do not add an empty `hue.yaml` package as a placeholder.

After pairing, record the runtime inventory before adding Git-owned Hue controls: bridge name, light entity IDs, room/zone/grouped-light entities, scenes, remotes or switches, and any disabled grouped-light entities worth enabling. Once those entity IDs exist, add packages, scripts, or scenes in Git against the observed IDs and keep credentials on the PVC. Leave UI-managed automations on the PVC unless intentionally moving a specific automation back to Git ownership.

Upstream references:

- `hass-oidc-auth` YAML configuration: <https://github.com/christiaangoossens/hass-oidc-auth/blob/main/docs/configuration.md>
- `hass-oidc-auth` Authentik guide: <https://github.com/christiaangoossens/hass-oidc-auth/blob/main/docs/provider-configurations/authentik.md>
- Home Assistant auth providers: <https://www.home-assistant.io/docs/authentication/providers/>
- Home Assistant HTTP reverse-proxy settings: <https://www.home-assistant.io/integrations/http/>
- Home Assistant Elgato Light integration: <https://www.home-assistant.io/integrations/elgato/>
- Home Assistant zeroconf integration: <https://www.home-assistant.io/integrations/zeroconf/>

After reconcile, acceptance should confirm:

1. The PVC is Bound with `nfs-csi-storage`.
2. The pod starts with `/config/custom_components/auth_oidc` installed.
3. `https://homeassistant.${cluster_domain}` does not serve `/onboarding.html` and reaches the OIDC welcome or Authentik login flow.
4. A `Home Assistant Users` member can sign in.
5. A `Home Assistant Admins` member receives administrator access.
6. `/?skip_oidc_redirect=true` still exposes the local Home Assistant fallback login once an owner has created local recovery credentials.

## Desk face light

The two desk Elgatos (`light.elgato_key_light_air_ambient` and
`light.elgato_key_light_air_camera`) keep the face evenly lit on the desk
camera as daylight changes. This behavior is Git-owned in
`kubernetes/apps/home-assistant/base/config/packages/code_first.yaml`; its
tuning values are UI-owned helpers.

It depends on the Elgato Facecam 4K having fixed exposure. In Elgato Camera Hub,
turn auto exposure off (ISO 7244 at the current shutter speed was right with the
curtain open), fix the white balance, and turn HDR off. With auto exposure on,
the camera brightens the picture when the room darkens and blows out the face.

How it works:

- The desk sensor also sees the Elgatos' own light (about 0.5 lx per brightness
  point, summed over both lights). Left in, the lights chase their own output and
  pulse. `sensor.desk_face_light_lux_sample` therefore subtracts
  `input_number.desk_face_light_spill_lux_per_pct` × the lights' current
  brightness each time `sensor.office_desk_illuminance` reports. Between
  reports it re-emits that corrected value every 10 s unchanged. A changed spill
  value takes effect at the next sensor report. The sensor reports about every
  5 minutes, so the lights react to daylight with up to that much delay.
- `sensor.desk_face_light_ambient_lux` averages those samples over 60 s
  (time-weighted), so a white screen briefly lighting the sensor is ignored.
- At or below `input_number.desk_face_light_dark_lux` the ambient light runs at
  `input_number.desk_face_light_max_pct`. At or above
  `input_number.desk_face_light_bright_lux` it runs at
  `input_number.desk_face_light_min_pct`. In between, brightness is linear in
  lux. The camera light runs at `input_number.desk_face_light_camera_ratio`
  percent of the ambient light, which corrects any left/right imbalance.
- Automation `desk_face_light_balance` changes a light only when its target
  moves by 3 points or more. The Elgato integration ignores `transition`, so
  the automation fades by hand in 5 steps about 1 s apart. It adjusts only
  lights that are on. It never turns a light on or off and never changes color
  temperature. If one light is unreachable, the other is still adjusted.
- Switching a light on (or a light coming back from unavailable), turning
  `input_boolean.desk_face_light_auto` on, or changing a slider jumps straight
  to the target.
- Bad tuning (bright lux not above dark lux, or min above max) and an
  unavailable sensor leave the lights alone.

None of the helpers set `initial:`, so the values tuned in the UI survive
restarts. On first deploy the switch is off and the sliders sit at their
minimums, so nothing acts until the user tunes and enables it.

Tuning (Auto off throughout steps 1–3; after each light change, wait for the next
`sensor.office_desk_illuminance` report, up to about 5 minutes):

1. Disable or delete any other automation that sets these lights' brightness,
   so two automations do not fight.
2. Measure the spill: with the curtain fixed, read `sensor.office_desk_illuminance`
   with both Elgatos off, then with both at 50%. Set **Desk Face Light Elgato
   Spill** to the difference divided by 100.
3. With both Elgatos **off**, read `sensor.office_desk_illuminance` with the
   curtain closed and fully open, and set dark and bright lux to those readings.
   Start with max 30%, min 5%, and a camera ratio of 100%. Then turn the switch on.
4. Take a camera snapshot at full daylight, at partial daylight, and with the
   curtain closed. Compare face brightness and left/right balance. Raise max if
   the curtain-closed face is darker than the daylight face, lower min if the
   daylight face is too bright, and adjust the ratio to even out the sides.
   If the lights pulse up and down every few minutes, the spill value is too
   low.

Behavior tests boot the pinned Home Assistant image in Docker against the real
package. Run them by hand when changing it; they are excluded from the CI
harness because of the 2.4 GB image:

```bash
python3 -m unittest discover -s tools/home_assistant/tests -p 'test_*.py' -v
```
