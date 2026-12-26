# Timing and recovery

All timestamps are UTC Unix seconds. The first interval slot is registration
time plus `interval_seconds`. Each later slot is measured from that grid, even
when a poll arrives late. A three-hour interval is 10,800 elapsed seconds.

A cron schedule uses five numeric fields in minute, hour, day of month, month,
day of week order. Use `*`, lists, ranges and steps. A restricted day of month
and day of week match with OR. For example, `0 0 31 2 1` runs on Mondays in
February, even though February has no 31st. A time matching both fields
produces one slot. A schedule with no possible match, such as `0 0 31 2 *`,
is rejected.

Use an explicit IANA time zone. The first slot is strictly after registration.
The schedule follows the local clock.

- In `America/New_York`, `30 2 * * *` skips March 8, 2026 because 02:30 is
  missing. It resumes March 9 at 06:30 UTC.
- For `30 1 * * *` on November 1, 2026, the first 01:30 (05:30 UTC) wins.
  The repeated 01:30 (06:30 UTC) produces no event.

## Polling after a delay

The owner polls for work. Each claim advances the schedule to the first
future slot and selects a bounded batch of elapsed slots. A poll within
`grace_seconds` of the newest slot counts as on time. The default is one
second. Keep the normal polling interval shorter than the grace period.

| Policy | Slots selected when three periods have elapsed |
| --- | --- |
| `skip` (default) | Just the newest slot if on time, otherwise none |
| `latest` | Just the newest slot, even when late |
| `catch_up` | The newest `catch_up_limit` slots, oldest first, up to 50 |

The batch limit includes a current on-time slot. For a schedule anchored at
00:00 UTC every three hours and first polled at 09:01, the three policies
produce zero events, 09:00 only, or 06:00 and 09:00 with a limit of two.
The next time is 12:00 in each case. These rules select new scheduled events.
They never retry a failed business operation.
