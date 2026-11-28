# Fresh-clone reproduction comparison

Reproduced from a fresh copy of the pack repository alone: the harness
was re-run in a temporary directory with no access to the original
outputs, no clone of any other repository, no Conan, and no package
manager. The deterministic harness is unit tests + threshold model +
digest check; live drills are recorded separately in drills/ and are
not part of the reproduction.

- Python: Python 3.12.3
- System: Linux 7.0.0-44-generic x86_64
- Fresh copy: temporary directory (removed after the run)
- Digest verification in fresh copy: PASS

| Output file | Committed SHA-256 | Reproduced SHA-256 | Result |
|---|---|---|---|
| threshold_model.json | 9bf4c4f764adfc344ffb362c947db31a72ad9b0ac784a7c2cff6a06ed12ac55b | 9bf4c4f764adfc344ffb362c947db31a72ad9b0ac784a7c2cff6a06ed12ac55b | MATCH |

Result: REPRODUCED. Every regenerated output is byte-identical to the committed output, and digest verification passes in the fresh copy.
