# Releasing Toolframe Scheduler

The PyPI project is `toolframe-scheduler`. Its version comes from
[`pyproject.toml`](../pyproject.toml). For version `0.1.0`, publish from
the exact tag `v0.1.0` on a commit reachable from `main`.

## Prepare the release

1. Update the version and run `uv lock --no-sources`. Keep runtime
   dependencies available on PyPI. Jobs remains an optional service
   for consumers and a test dependency here.
2. Run [package validation](../CONTRIBUTING.md#package-validation) from
   the checkout. Check the installation instructions and the
   [report example](../examples/scheduled-report/README.md) with one Core
   and SQLite.
3. Merge the reviewed change through a pull request. Require
   `validate (ubuntu-24.04)`, `branch-policy`, `code-quality` and
   `commit-policy`. Check the resulting `main` run and tag the reviewed
   commit.

## Configure Trusted Publishing

Create the GitHub environment `pypi` and restrict deployment to release
tags. Configure a [PyPI Trusted Publisher](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
for the project. Use a pending publisher for the first release.

| Field | Value |
| --- | --- |
| PyPI project | `toolframe-scheduler` |
| GitHub owner | `toolframe` |
| Repository | `toolframe-scheduler` |
| Workflow filename | `publish.yml` |
| Environment | `pypi` |

Only the publish job can request an OIDC token. No PyPI token secret is
needed. Pull requests, pushes to `main` and tag creation do not publish.

## Publish and verify

Dispatch [the publishing workflow](../.github/workflows/publish.yml)
at the release tag. For example, after the tag is available upstream,
run the following command from the repository.

```sh
gh workflow run publish.yml --ref v0.1.0
```

The workflow checks the tag, dispatched commit and `main` history before
running the complete package validation again. The publish job downloads
only that attempt's wheel and source archive. It compares both filenames
and SHA-256 digests with the validation result before uploading to PyPI.

The final job checks the release metadata and downloads both files from
PyPI. It verifies each digest against the validated build and installs
each archive in a separate clean environment. Review this job before
announcing the release. If it fails after upload, inspect the published
files and original digests first. PyPI files cannot be replaced under
the same name.

## README links on PyPI

Keep links to repository files relative in `README.md`. The pinned
Hatch metadata hook resolves inline links against the GitHub `main`
branch for the wheel and source archive descriptions. It preserves
fragments, external URLs and images. Use absolute image URLs that
work on PyPI. Package validation renders both descriptions, compares
them with the source README and checks local files and heading anchors.
