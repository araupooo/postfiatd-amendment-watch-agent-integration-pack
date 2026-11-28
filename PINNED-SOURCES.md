# Pinned sources

## Pinned commit

- Repository: https://github.com/postfiatorg/postfiatd
  (fork https://github.com/araupooo/postfiatd has the same HEAD)
- Commit: `0085a1ff885d6a446369cf73a4430f75af22be55`
- Message: Merge pull request #50 from postfiatorg/hotfix/upstream-hardening-1.0.9
  ("1.0.9: backport the upstream 3.4.1 payment engine overflow fix", 2026-10-10)
- Tree SHA: `78944f75f2156312289ee341e5d23a2fb34fba28`
  (verified against the GitHub API commit payload for both repositories)
- Parents (from the API; the local checkout is shallow):
  `a638f3b51157a3bf1648ce50d165abe09a7e65b2`,
  `254160efc5ba600fa89cd17ad7081636b2991a47`

A 38-hex string circulated with the earlier assessment
(`0085a1ff885d6a446369cf73a4430f7d6e2b06`) is not a valid SHA-1 and
resolves nowhere (GitHub API returns 422, "No commit found for SHA").
Every claim in this pack is pinned to the 40-hex commit above, not to
that string. If a different commit was intended, the inventory must be
re-run against it.

## Vendored files

32 files, 831,053 bytes total, in `evidence/pinned-sources/` (verbatim
copies of the pinned tree). Each file was verified against the GitHub API
(`GET /repos/postfiatorg/postfiatd/git/blobs/<blob-sha>`): the API blob
size matches the local file size exactly for 30 of the 32 files. The
remaining two — `src/xrpld/app/ledger/Ledger.h` and
`src/xrpld/app/misc/ValidatorList.h` — could not be cross-checked
because the unauthenticated GitHub API rate limit was hit while checking
them; their citations come from the local checkout only and are marked
as such in `evidence/pinned-tree-manifest.json` (`api_match: false`).
Per-file blob SHA-1, size and SHA-256 are in
`evidence/pinned-tree-manifest.json`; `evidence/pinned-tree-paths.txt`
lists every file in the pinned tree (1,783 paths). The 17 files that
overlap with the earlier emergency-stop pack's vendored set have
identical blob SHA-1 and SHA-256 values there — a second, independent
check that both packs cite the same tree.

| File | Size (bytes) | SHA-256 |
| --- | --- | --- |
| `include/xrpl/basics/chrono.h` | 3730 | `d73a75586736758075150cf8ae84e6046e8a1140f5dd7348af925906b7bfb8b8` |
| `include/xrpl/protocol/ErrorCodes.h` | 10095 | `4bd02bab80e50e13a6c36415000a36d807324efba386eadf7563ae38a67c897b` |
| `include/xrpl/protocol/SystemParameters.h` | 3242 | `1ddb7af3e76708103ed5a43320fbeceeaa9b95ed06a436020790a12c55226fcc` |
| `include/xrpl/protocol/detail/features.macro` | 10479 | `c564926fa081d8ef09f65976f66f8e712cecf58ee1c68e0abf58345eea00e772` |
| `include/xrpl/protocol/detail/ledger_entries.macro` | 24140 | `26fd13beaaed3b071671dd21c5350fdc8655c18282c4e1cb8ba2daf210fcc53b` |
| `include/xrpl/protocol/detail/sfields.macro` | 23119 | `eaf93c4dcc56d86e58be51d1acab71c90e3f64fc4bc79806882a5458d62c20e3` |
| `include/xrpl/protocol/jss.h` | 38273 | `e38a741a78772a6c0d65dd3e41885433c5a0965faad94c09c90bbb4d57ca698b` |
| `src/libxrpl/ledger/ReadView.cpp` | 2471 | `5ff836957787718007ecb643ee08bd9b552aeaebd179853a79236293380bb17b` |
| `src/libxrpl/ledger/View.cpp` | 123511 | `a2457d6e70129bf87e9b4fc27b96ba121302d3954609a9de7c496b22fe415b70` |
| `src/libxrpl/protocol/Feature.cpp` | 14194 | `01adccf826614b489c1db5b091623c44f4981b4f94a6d404c108522d4bf54b7c` |
| `src/libxrpl/protocol/Indexes.cpp` | 16441 | `d47d6908a488111b3fc0009ebfa5d11cec958526b76141b2866b9c35f3b4f8cf` |
| `src/libxrpl/protocol/InnerObjectFormats.cpp` | 6350 | `9d508c110a2078813d86b216fe4152ed49675555042b633bf0fab733ea5e4b9e` |
| `src/xrpld/app/consensus/RCLConsensus.cpp` | 37567 | `72716393a820832d7fd6f6084f4ac9534fdc7ccf09c10f5aa8d2f129828a0cee` |
| `src/xrpld/app/consensus/RCLValidations.cpp` | 9726 | `cf96cc049a4050d61926c57af4e5021845ee0e0553ff25daf66354f800ccbd32` |
| `src/xrpld/app/ledger/Ledger.cpp` | 33022 | `8c56833ab46470050f355c06efec642ed4054209ffcb63084aca9da734f82516` |
| `src/xrpld/app/ledger/Ledger.h` | 12026 | `a774ae8608fab05260de0154918f34e65da6cef094f656c58f2fa1202bd89786` |
| `src/xrpld/app/ledger/detail/LedgerMaster.cpp` | 70382 | `eff20a953d6b6fafe7ca44a2999a4c90c5ef62eea82e43baed8ba3e959da5ef1` |
| `src/xrpld/app/misc/AmendmentTable.h` | 6822 | `d894f30165ac115c5e3f5855ca9901ca01c8869fcf173ea455e7af9c0cd76260` |
| `src/xrpld/app/misc/NetworkOPs.cpp` | 158487 | `00d9166875577d5e620b3954ec107b0ba81b3884f180463fbcff169a2304991d` |
| `src/xrpld/app/misc/ValidatorList.h` | 30156 | `574b96520e38999a3a3ecd9d326a39ad02f0a1511a72f95a7f86fc34e46f1496` |
| `src/xrpld/app/misc/ValidatorVoteTracker.cpp` | 5752 | `a5d5b81928bf992ea3e7530c05a1552184e55989f7d47ec847a7eb3de1626e80` |
| `src/xrpld/app/misc/ValidatorVoteTracker.h` | 2555 | `95734e7ae9f1ed411df3f2821c112f625cc4d63a752a46e25f86adea60ff8c5c` |
| `src/xrpld/app/misc/detail/AmendmentTable.cpp` | 34890 | `17442288c19bbf1cf0da1a85e596e3add6218757ec91a22f353cd03e2edbaf33` |
| `src/xrpld/app/tx/detail/Change.cpp` | 25990 | `0adcc813ae9cf1d915d77e45b5e2c7e8f780b44a2daea91ef3a06f87706a0150` |
| `src/xrpld/core/Config.h` | 13386 | `e7a18a4739593f507074e0e4de808b471e6f255bd2d0e71551558bb25b1e2498` |
| `src/xrpld/core/detail/Config.cpp` | 43477 | `95c64fef64dd41bd505f7e1536cf03c4dfe733238a201d021109e079ca7cd639` |
| `src/xrpld/rpc/detail/Handler.cpp` | 12056 | `fa498f7b2af8e346b89d21edd6b82298174b4faab1c54fb47d2b95214d8b38fb` |
| `src/xrpld/rpc/handlers/Feature1.cpp` | 3271 | `cade4cfd3b540a424fe51b9e6a5b05ff3619d0e17374f9001b602d510be8197a` |
| `src/xrpld/rpc/handlers/LedgerEntry.cpp` | 27977 | `d409e53c1f096b0038338003aadc94a4c9034c902472ccf703972e5a28e483f9` |
| `src/xrpld/rpc/handlers/ServerInfo.cpp` | 9614 | `25e33d756edaf452c2f1b5167a6ebe57dead5a6ea57b5e2db966131e4bc4ced7` |
| `src/xrpld/rpc/handlers/Subscribe.cpp` | 14068 | `769d0883e0d20f335eeb1cb3b3ba4423361e120704b64b4654c3f44b9f683af5` |
| `src/xrpld/rpc/handlers/ValidatorVotes.cpp` | 3784 | `6fd0e839ed1b1161d392a41b89a0c557f05dc54054b575121cccdbbb508dc693` |

`Ledger.h` and `ValidatorList.h` are marked API-unverified in the
manifest (rate limit, not a mismatch). Every other file's API blob size
matches its local size exactly.
