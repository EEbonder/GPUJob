# Exact file subset

Register `photos` on both hosts. Outside the project, write one root-relative file name per line to your list. From this directory use

```bash
gpujob plan read_subset.py --on worker:cpu --manifest photos=/absolute/path/to/list.txt
gpujob run read_subset.py --on worker:cpu --manifest photos=/absolute/path/to/list.txt --wait
```

The example reads just the listed files via GPUJOB_PATHS. It takes no model arguments. Data paths point to peer originals when hashes match, or to private files for differences.
