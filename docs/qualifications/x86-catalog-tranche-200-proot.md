# x86 catalog tranche 200: Bionic PRoot qualification

Date: 2026-12-30  
Branch: `qualify/x86-coinstall-directory-policy-2026-12-29`  
Code head: `f7a16d3ac029b15634f7ebf393175c0042adf117`  
Workflow: run `52655353294`, job `162950343544`

## Selection and conversion

The job verified the pinned prior x86 state (327 historical signed identities), the current signed APT indexes, the x86 bootstrap, source file modes, and exact source collisions. It selected 432 roots and one dependency-closed lane with 520 distinct conversion keys: 320 exact prior cache identities plus 200 net-new identities. The other 5 of 325 current prior cache hits were outside this bounded lane and are reported separately. Two historical prior identities are stale against the current index.

All 200 batches completed with zero failed batches. The 659-path x86 shared-directory header gate passed. Empty `pyunbound` metadata is accepted only when all file-tag arrays are empty; partially populated metadata still fails. RPM file collision checks and test signing completed. The signed source manifest has 520 rows, SHA-256 `f3c4c87c4a93858f5b4751d5f5a6cc87150ce2516560828024cfba55b1ee6ba1`, and verified with the retained public key, fingerprint `08C8701DB5FD7333B8E6A63F960AB713C7D2089F`. This is an ephemeral qualification signer.

## Runtime results

Backend: pinned `proot-termux` `0317fa618432d7350f2f2d7a4bc941144cde5643`, Termux Runtime x86_64 PRoot, network isolated. The runtime used the qualified bootstrap inner ZIP SHA-256 `d10250679dc34fcc2f280439a4e39a77a6e7b0222b5f51e5077c5c6916fc975e` and executed `dnf5 --version`; stdout reported DNF5 and libdnf5 `5.4.2.1`.

The local signed repo canary queried, installed, executed, and history-undid `wakatime-cli-2.28.5-0.x86_64`. Its executable printed `2.28.5`; sorted installed NEVRA output matched before and after undo at SHA-256 `bfee7cb29c13d886ac3ee04756938ee4398d9aed704e3ccb089ee400bbb18948`.

The expanded `hello-2.12.3-1.x86_64` canary printed `hello (GNU Hello) 2.12.3`, then history undo removed it; its before/after sorted NEVRA output has the same SHA-256 above. `htop-3.5.3-0.x86_64` also installed, printed `htop 3.5.3`, and history undo completed; the workflow’s before/after NEVRA comparison passed.

The signed `dbus-1.16.6-0.x86_64` query matched its RPM header, including epoch `0`. DNF installed it without the previously observed `dbus-uuidgen: not found` error. Before install, the machine-id file was absent; install created a nonempty file with SHA-256 `74d4874ba2df19362a75e9f132b88c90edf8af0679fc2557d24d90b8b45f0cc4`. The daemon version command succeeded.

The session `ListNames` transaction did not run: `dbus-daemon` could not bind its session socket in the network-isolated PRoot (`Failed to listen on socket "dnf-x86-qualification-52655353294": Permission denied`). A prior attempt using its default filesystem socket under Termux `tmp` failed with the same permission error. The machine-id after undo, D-Bus session IPC, and the later paired glibc/elfutils directory install/undo tests therefore remain unverified in this run.

SuperTux was deliberately held from the co-installable lane because `supertux-data` and previously qualified `fortune` claim `share/games` with conflicting source modes (0755 versus 0700). No playable X11 claim is made. Six packages remain deferred above the 128 MiB cap (5,907,356,648 aggregate signed-source bytes); 66 roots remain blocked and 17 are closure-deferred.

## Evidence and limits

Evidence artifact `18202111485`, SHA-256 `1d42c8af9594c1b0ef41212149d5c3f6f382527d5d53851018b414ed5f34da8c`, contains the signed manifest, public test key, exact plan/accounting, and runtime logs. It does not contain the signed RPM payload/cache: the later package artifact upload steps were skipped because the D-Bus session check failed. These 200 conversions are therefore verified in CI and represented by a verified signed manifest, but are not a downloadable release or a complete user-installable catalog artifact.

This was a disposable Linux-hosted Bionic PRoot runtime, not a physical Android device or an SELinux-enforcing MicroVM. No production signer, release, Pages publication, merge, default branch, or PR #13 was used or changed.
