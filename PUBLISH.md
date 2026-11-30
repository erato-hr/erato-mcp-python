# Publishing `erato-mcp` 0.1.0

Local artifacts are ready under `dist/`:

- `erato_mcp-0.1.0-py3-none-any.whl`
- `erato_mcp-0.1.0.tar.gz`

Git tag: `v0.1.0`

## Create GitHub repo

```bash
cd erato-mcp-python
gh auth login -h github.com
gh repo create erato-hr/erato-mcp-python --public --source=. --remote=origin --push
git push origin v0.1.0
```

Pushing tag `v*` triggers `.github/workflows/publish.yml` (Trusted Publishing / OIDC). Configure the PyPI project `erato-mcp` to trust this GitHub repo, or upload manually:

```bash
pip install twine
twine upload dist/*
```

Until the package is on PyPI, monorepo consumers use the path dependency:

- `test-mcp-server`: `[tool.uv.sources] erato-mcp = { path = "../erato-mcp-python", editable = true }`
- `erato-ai-agents-framework`: optional extra `mcp-analytics` → `erato-mcp>=0.1.0` (install from path/git until PyPI is live)
