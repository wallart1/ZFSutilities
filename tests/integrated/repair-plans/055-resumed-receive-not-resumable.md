# Repair plan 055 — a resumed receive is not resumable again

Status: **EXECUTED 2026-12-05 and VERIFIED 2026-12-08.** The resume branch
of `bin/zfs-send-receive` now builds the resumed receive as `-u -s`, and
the logged `zfs receive` line shows that command. The second scenario the
plan asks for is `offsite-gui-cancel-stops-resumed-transfer`, and it
passed in `results/run-20261208-220238-j11-payload-e2e` together with
`offsite-gui-cancel-stops-transfer`. The message reference and the user
guide sentence the plan names are in place. The plan is closed and is
pruned when its release publishes.

- **Finding**: F-055, found by `j11-payload-e2e`, run
  `results/run-20261205-170637-j11-payload-e2e` (the
  `offsite-gui-cancel-stops-transfer` scenario).
- **Root cause**: `bin/zfs-send-receive`, the resume branch of the
  per-dataset loop, builds the receive as `receiveoptions=""` and logs
  `INFO: zfs receive  <dataset>`. Ordinary receives carry
  `-s` (`receive_s_option`), which is what makes an interrupted receive
  keep its partial state. A resumed receive without `-s` is a one-way
  receive: when it is interrupted (a cancel, a lost connection, a reboot),
  ZFS rolls the partial dataset back to nothing a couple of seconds later.
  Measured in a guest on OpenZFS 2.3.9, with a 4 MiB volume paced at
  64 KiB/s and signalled by process group five seconds in:
  - resumed with `-s`: the dataset stays, the token advances;
  - resumed without `-s`: the dataset is gone about two seconds later
    (the pool history shows a kernel `destroy` of that objset, with no
    user command).
- **Proposed change**: in the resume branch, give the resumed receive
  `-u -s`, unconditionally: a token exists only because the interrupted
  receive was resumable (the full-copy path forces `-s`). The logged
  `zfs receive` line then shows the real command.
- **Blast radius**: `bin/zfs-send-receive` (resume path only);
  `tests/test-zfs-send-receive*` fixtures that pin the logged receive
  command for a resume; `docs/docs/messages/index.md` and the user guide
  sentence on resuming after a cancel. No installer change.
- **Verification**: rerun `j11-payload-e2e`; a second scenario that
  cancels a *resumed* transfer and expects the token to survive should
  then pass (it is the shape the finding was discovered with).
