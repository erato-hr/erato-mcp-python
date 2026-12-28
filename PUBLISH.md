# Publishing `erato-mcp`

Current package version in-tree is **0.4.0**. Check [PyPI](https://pypi.org/project/erato-mcp/) separately for published versions.

## Version bump

Update **both** before tagging a release (they must match):

| File | Field |
|------|--------|
| `pyproject.toml` | `project.version` |
| `src/erato_mcp/version.py` | `__version__` |

`__init__.py` only re-exports `version.py`; analytics events use the same value. `tests/test_core_api.py::test_version_matches_pyproject` guards against drift.

Also update the “Current package version” line at the top of this file.

## Build / tag

Local Docker images that need the in-tree SDK can use:

```bash
# from monorepo root — currently applies to agents (eratoexpert-agents)
./build-images.sh --local-erato-mcp agents
```

Build artifacts with `python -m build` under `dist/`, then tag `vX.Y.Z`.

## Create / update GitHub repo

```bash
cd erato-mcp-python
gh auth login -h github.com
gh repo create erato-hr/erato-mcp-python --public --source=. --remote=origin --push
git push origin v0.2.4
```

Pushing tag `v*` triggers `.github/workflows/publish.yml` (Trusted Publishing / OIDC). Configure the PyPI project `erato-mcp` to trust this GitHub repo, or upload manually:

```bash
pip install twine
twine upload dist/*
```
