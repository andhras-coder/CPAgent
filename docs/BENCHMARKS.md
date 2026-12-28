# Benchmarks

Cloud measurements and offline model quality measurements are pending. The synthetic mock tests exercise job state and asset handling. They do not measure model throughput or accuracy.

Run 30-second and 120-second synthetic speech samples in English, Telugu, and mixed programming terminology. Record cold model load, wall time, peak resident memory, scratch bytes, and human-scored timing and translation errors. On a verified INR 0 workspace, additionally record actual ingress, egress, runtime and all billable meters. Include a browser-disconnect test and verify cleanup with both API and worker failures before deriving production limits.