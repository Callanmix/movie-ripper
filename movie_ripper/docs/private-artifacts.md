# Private artifact requirements

This document keeps the public repo shareable while recording the non-public items the ripper still depends on.

## Required private inputs

The following items are not intended to be committed to git and should live on the host or in a private environment file:

- TMDB API key for metadata lookup
- Any private MakeMKV or Blu-ray key material required for protected discs
- Machine-specific drive mappings and optical device paths
- Local media storage roots and archive destinations for the host system
- Discord webhook URL or any other deployment secrets

## Local pattern

Use a machine-local `.env` file that mirrors the example values in [v2/.env.example](../.env.example), but keep the real values out of git.

## Safe review rules

- Keep example values in the checked-in files.
- Never commit a real API key, webhook URL, or Blu-ray key material.
- Document any local-only file or directory that is required to make the workflow run.
- Keep generated state, logs, and temporary media under the runtime directories rather than versioned source directories.

## Validation checklist

Before handing these scripts to another operator, confirm that:

1. `.env` is present locally and contains real values.
2. `config/config.yaml` is present locally and matches the host layout.
3. The private Blu-ray key files are mounted or installed where the MakeMKV container expects them.
4. The active rip loop still runs from the same operational entry points without manual code edits.
