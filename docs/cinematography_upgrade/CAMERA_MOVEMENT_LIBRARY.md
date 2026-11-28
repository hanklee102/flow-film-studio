# Camera Movement Library (74 Structured Movements — Categories A–G; Historical 61-Move Baseline Table)

> **P0–P5.5 Update Notice:** The live `CAMERA_MOVEMENT_REGISTRY` in `studio/cinematography/movement_registry.py` now holds **74 structured movements** across **7** categories (`A–G`, 0 orphans, expanded with +13 P0–P3 movements including `micro_slider_left`/`right`, `through_opening_push`, `reveal_from_blur`, `body_mounted_snorricam`, `locked_timelapse`, etc.). Under **P5 / P5.5 Steven Katz Harmonization**, non-push movement fallbacks no longer route into `slow_push_in`/`dolly_in`/`drone_push_in`, all `FORWARD_PUSH_ZOOM_MOVEMENTS` obey the `<= 20%` scene cap & `>= 2` cooldown, and Optical Coupling forbids pairing `>= 75mm` telephoto lenses with Z-dolly/push-in. The table below preserves the original 61-movement baseline catalog for historical reference.

- **Rack Focus (`rack_focus`)** is explicitly classified as `execution_domain = LENS_FOCUS_OPERATION` (not physical camera translation).
- **Category G (`G_TRANSITION_ORIENTED`)** movements are explicitly classified as `execution_domain = EDIT_TRANSITION` with `prefer_in_editing = True`.

## A_DOLLY_TRACKING (12 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `dolly_in` | Dolly In | `CAMERA_TRANSLATION` | `subtle` | `low` | `low` | `False` | `slow_push_in` |
| `dolly_out` | Dolly Out | `CAMERA_TRANSLATION` | `subtle` | `low` | `low` | `False` | `slow_pull_back` |
| `slow_push_in` | Slow Push In | `CAMERA_TRANSLATION` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `slow_pull_back` | Slow Pull Back | `CAMERA_TRANSLATION` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `tracking_forward` | Tracking Forward | `CAMERA_TRANSLATION` | `moderate` | `medium` | `medium` | `False` | `dolly_in` |
| `tracking_backward` | Tracking Backward | `CAMERA_TRANSLATION` | `moderate` | `medium` | `medium` | `False` | `steadicam_follow` |
| `tracking_sideways` | Tracking Sideways | `CAMERA_TRANSLATION` | `moderate` | `medium` | `medium` | `False` | `slow_pan` |
| `truck_left` | Truck Left | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `slow_pan` |
| `truck_right` | Truck Right | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `slow_pan` |
| `tracking_follow` | Tracking Follow | `CAMERA_TRANSLATION` | `moderate` | `medium` | `low` | `False` | `steadicam_follow` |
| `tracking_lead` | Tracking Lead | `CAMERA_TRANSLATION` | `moderate` | `medium` | `medium` | `False` | `dolly_out` |
| `over_the_shoulder_tracking` | Over-the-Shoulder Tracking | `CAMERA_TRANSLATION` | `subtle` | `medium` | `medium` | `False` | `slow_push_in` |

## B_ZOOM (7 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `slow_zoom_in` | Slow Zoom In | `OPTICAL_ZOOM` | `subtle` | `low` | `low` | `False` | `slow_push_in` |
| `slow_zoom_out` | Slow Zoom Out | `OPTICAL_ZOOM` | `subtle` | `low` | `low` | `False` | `slow_pull_back` |
| `crash_zoom` | Crash Zoom | `OPTICAL_ZOOM` | `aggressive` | `high` | `high` | `False` | `slow_push_in` |
| `snap_zoom` | Snap Zoom | `OPTICAL_ZOOM` | `aggressive` | `high` | `medium` | `False` | `locked_off_static` |
| `dolly_zoom` | Dolly Zoom | `OPTICAL_ZOOM` | `aggressive` | `very_high` | `high` | `False` | `slow_push_in` |
| `reverse_dolly_zoom` | Reverse Dolly Zoom | `OPTICAL_ZOOM` | `aggressive` | `very_high` | `high` | `False` | `slow_pull_back` |
| `optical_zoom_reveal` | Optical Zoom Reveal | `OPTICAL_ZOOM` | `moderate` | `medium` | `low` | `False` | `slow_pull_back` |

## C_PAN_TILT (8 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `slow_pan` | Slow Pan | `CAMERA_ROTATION` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `fast_pan` | Fast Pan | `CAMERA_ROTATION` | `moderate` | `medium` | `medium` | `False` | `slow_pan` |
| `whip_pan` | Whip Pan | `CAMERA_ROTATION` | `aggressive` | `high` | `high` | `True` | `whip_pan_transition` |
| `tilt_up` | Tilt Up | `CAMERA_ROTATION` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `tilt_down` | Tilt Down | `CAMERA_ROTATION` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `whip_tilt` | Whip Tilt | `CAMERA_ROTATION` | `aggressive` | `high` | `high` | `True` | `tilt_up` |
| `pan_reveal` | Pan Reveal | `CAMERA_ROTATION` | `moderate` | `low` | `low` | `False` | `slow_pan` |
| `tilt_reveal` | Tilt Reveal | `CAMERA_ROTATION` | `subtle` | `low` | `low` | `False` | `tilt_up` |

## D_ROTATIONAL (7 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `arc_shot` | Arc Shot | `CAMERA_ROTATION` | `moderate` | `high` | `high` | `False` | `slow_push_in` |
| `partial_orbit` | Partial Orbit | `CAMERA_ROTATION` | `moderate` | `high` | `high` | `False` | `arc_shot` |
| `orbit_180` | 180-Degree Orbit | `CAMERA_ROTATION` | `aggressive` | `very_high` | `critical` | `False` | `partial_orbit` |
| `orbit_360` | 360-Degree Orbit | `CAMERA_ROTATION` | `aggressive` | `very_high` | `critical` | `False` | `partial_orbit` |
| `circular_tracking` | Circular Tracking | `CAMERA_ROTATION` | `moderate` | `high` | `high` | `False` | `arc_shot` |
| `rotational_reveal` | Rotational Reveal | `CAMERA_ROTATION` | `moderate` | `high` | `high` | `False` | `pan_reveal` |
| `dutch_roll` | Dutch Roll | `CAMERA_ROTATION` | `moderate` | `medium` | `medium` | `False` | `subtle_handheld` |

## E_VERTICAL (8 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `pedestal_up` | Pedestal Up | `CAMERA_TRANSLATION` | `subtle` | `low` | `low` | `False` | `tilt_up` |
| `pedestal_down` | Pedestal Down | `CAMERA_TRANSLATION` | `subtle` | `low` | `low` | `False` | `tilt_down` |
| `crane_up` | Crane Up | `CAMERA_TRANSLATION` | `moderate` | `high` | `medium` | `False` | `slow_pull_back` |
| `crane_down` | Crane Down | `CAMERA_TRANSLATION` | `moderate` | `high` | `low` | `False` | `dolly_in` |
| `jib_reveal` | Jib Reveal | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `pedestal_up` |
| `boom_up` | Boom Up | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `pedestal_up` |
| `boom_down` | Boom Down | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `pedestal_down` |
| `overhead_descending` | Overhead Descending Shot | `CAMERA_TRANSLATION` | `moderate` | `high` | `high` | `False` | `tilt_down` |

## F_CINEMATIC_BEHAVIOR (12 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `locked_off_static` | Locked-Off Static | `CAMERA_BEHAVIOR` | `static` | `low` | `low` | `False` | `locked_off_static` |
| `subtle_handheld` | Subtle Handheld | `CAMERA_BEHAVIOR` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `aggressive_handheld` | Aggressive Handheld | `CAMERA_BEHAVIOR` | `aggressive` | `medium` | `high` | `False` | `subtle_handheld` |
| `steadicam_follow` | Steadicam Follow | `CAMERA_BEHAVIOR` | `moderate` | `medium` | `medium` | `False` | `tracking_forward` |
| `gimbal_tracking` | Gimbal Tracking | `CAMERA_BEHAVIOR` | `moderate` | `medium` | `medium` | `False` | `dolly_in` |
| `slow_floating_camera` | Slow Floating Camera | `CAMERA_BEHAVIOR` | `subtle` | `low` | `low` | `False` | `locked_off_static` |
| `parallax_movement` | Parallax Movement | `CAMERA_BEHAVIOR` | `subtle` | `medium` | `medium` | `False` | `truck_right` |
| `rack_focus` | Rack Focus | `LENS_FOCUS_OPERATION` | `subtle` | `medium` | `low` | `False` | `locked_off_static` |
| `foreground_reveal` | Foreground Reveal | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `truck_left` |
| `depth_reveal` | Depth Reveal | `LENS_FOCUS_OPERATION` | `subtle` | `medium` | `medium` | `False` | `rack_focus` |
| `low_angle_tracking` | Low-Angle Tracking | `CAMERA_TRANSLATION` | `moderate` | `medium` | `low` | `False` | `slow_push_in` |
| `high_angle_tracking` | High-Angle Tracking | `CAMERA_TRANSLATION` | `subtle` | `medium` | `low` | `False` | `slow_push_in` |

## G_TRANSITION_ORIENTED (7 movements)

| Movement ID | Display Name | Domain | Intensity | Complexity | Lip-Sync Risk | Edit-Preferred | Fallback |
|---|---|---|---|---|---|---|---|
| `whip_pan_transition` | Whip Pan Transition | `EDIT_TRANSITION` | `aggressive` | `low` | `low` | `True` | `locked_off_static` |
| `match_movement_transition` | Match Movement Transition | `EDIT_TRANSITION` | `subtle` | `medium` | `low` | `True` | `dolly_in` |
| `object_wipe` | Object Wipe | `EDIT_TRANSITION` | `moderate` | `medium` | `low` | `True` | `locked_off_static` |
| `foreground_occlusion_transition` | Foreground Occlusion Transition | `EDIT_TRANSITION` | `subtle` | `medium` | `low` | `True` | `foreground_reveal` |
| `motion_matched_cut` | Motion-Matched Cut | `EDIT_TRANSITION` | `subtle` | `low` | `low` | `True` | `locked_off_static` |
| `push_in_to_close_up` | Push-In to Close-Up | `EDIT_TRANSITION` | `subtle` | `low` | `low` | `True` | `slow_push_in` |
| `pull_back_reveal` | Pull-Back Reveal | `EDIT_TRANSITION` | `subtle` | `low` | `low` | `True` | `slow_pull_back` |
