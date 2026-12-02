# Publishing `erato-mcp` 0.2.4

Build artifacts with `python -m build` under `dist/`, then tag `v0.2.4`.

## Create GitHub repo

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

Until the package is on PyPI, monorepo consumers use the path dependency:

- `test-mcp-server`: `[tool.uv.sources] erato-mcp = { path = "../erato-mcp-python", editable = true }`
- `erato-ai-agents-framework`: optional extra `mcp-analytics` → `erato-mcp>=0.2.0` (install from path/git until PyPI is live)
