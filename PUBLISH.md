# Publishing `erato-mcp`

Current package version in-tree: **0.3.1**. Last PyPI: **[0.3.0](https://pypi.org/project/erato-mcp/0.3.0/)**.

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
