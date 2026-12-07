# Scripts

<!-- Moved from the root CLAUDE.md, 2026-12-07 (Claude Code doctor cleanup) -->

## Local GitHub Actions Testing with act

The project includes configuration for testing GitHub Actions workflows locally using [act](https://github.com/nektos/act).

### Configuration Files

- `.actrc` - act configuration with Ubuntu 24.04 image and verbose logging

### Running Tests Locally

Use the provided script for easy local testing:

```bash
# Run main Python package tests (default)
./scripts/test-local-ci.sh

# Run with specific Python version
./scripts/test-local-ci.sh --python-version 3.11

# List all available jobs
./scripts/test-local-ci.sh --list-jobs

# Show what would be executed (dry run)
./scripts/test-local-ci.sh --dry-run

# Run all workflows
./scripts/test-local-ci.sh --workflow all
```

### Available Workflows

1. **pythonpackage** - Main test suite: fast tests, provider samples, and test collection verification
2. **documentation** - Documentation build and deployment
3. **codeql** - Security analysis

### Direct act Commands

```bash
# Run main test workflow
act -W .github/workflows/pythonpackage.yml

# Run with specific Python version
act -W .github/workflows/pythonpackage.yml --matrix python-version:3.11

# List all jobs in a workflow
act -W .github/workflows/pythonpackage.yml --list
```
