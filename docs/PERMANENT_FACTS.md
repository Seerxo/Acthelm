# Permanent facts

This file contains only stable, founder-confirmed facts. Binding rules live in the
[constitution](../CLAUDE.md) and [Git workflow](GIT_WORKFLOW.md). Dated or mutable
execution state belongs in [`operations/ACTIVE_WORK.md`](operations/ACTIVE_WORK.md);
founder decisions and their status belong in [`operations/DECISIONS.md`](operations/DECISIONS.md).
Never store secrets, credentials, personal data, pending CI, mutable SHAs, or unverified
production claims here.

## FACT-01 · Repository responsibilities

- **Fact:** `Seerxo/Acthelm` is the only active repository for development and CI (renamed from
  `Seerxo/seerxo-os`; same repository). Code identities name `seerxo/acthelm`. Stage C publishes from the fork
  `seerxo-agent/acthelm` (GitHub fork of `Seerxo/Acthelm`). `seerxo-agent/seerxo-os` left the fork network and can
  no longer open PRs upstream; it has no Stage C role. `Seerxo/os` is archived and
  read-only; it has no release, migration or CI role.
- **Production identity:** the signed production release identity is moved to `seerxo/acthelm` only by a
  founder-signed policy and a founder-signed ledger rebase; a code change never moves it. Until that migration is
  complete the signed chain names the previous name, and no new repository with that name may be created in the
  organisation. Current production state is recorded in [`operations/ACTIVE_WORK.md`](operations/ACTIVE_WORK.md).
- **Consequence for agents:** do not move routine engineering back to the previous private
  self-hosted CI path. Source migration does not establish production migration. See
  [DEC-001](operations/DECISIONS.md#dec-001-public-repository-is-the-development-path).

## FACT-02 · Image binding

- **Fact:** the binding rule for every new release: the host applies only content-addressed image IDs that a
  founder `prepare` built and recorded in a root-owned build record keyed by the tree's image inputs
  (`inputs_digest`, which excludes `docker-compose.yml`). A release manifest names exactly those IDs, or the
  running bound set when the image inputs are unchanged; the host refuses anything else. When present, `x-bound-images` in `docker-compose.yml`
  repeats them for a host whose verifier predates binding (bootstrap); they are written in a compose-only commit
  after `prepare`, and `tests/test_bound_pins_match_tree.py` fails if they do not name the tree's own inputs. A
  tree without pins claims nothing. (Design: `docs/security/RELEASE_GATEWAY.md`.)

## FACT-03 · Desk build

- **Fact:** the Desk is built from `desk/` in the image (`Dockerfile`, stage `desk`); its built page is not in git. CI builds it on
  the runner and in that stage and fails on any difference between the two (`frontend.yml`; a copy is in
  `tests/fixtures/ci_snapshot/`). Its `desk-build` meta tag is a 12-hex sha256 of `desk/src` and `desk/index.html`, so every source change also
  changes that tag. (`desk/vite.config.ts`.)
- **What that does not give:** git no longer holds the text of the page that ships, so a diff shows only its sources and lockfile. The
  release host builds its own image, and no check compares that page with CI's; the release is bound to it by image ID (FACT-02).
- **In `app/static`:** `index.html` is a placeholder for tests and `desk.html` is an old build that nothing serves. Neither enters the
  image (`.dockerignore`). The manifest, `sw.js` and icons are copies of `desk/public`, and CI compares them.

## FACT-04 · Host names and host-installed controls

- **Fact:** repository tooling names hosts only by generic SSH aliases (`company-os-host`), never by provider
  or address; the founder's SSH configuration must map the alias. Network controls that protect the host's
  co-hosted services are host-installed and founder-maintained, not shipped from this repository; see
  [`scripts/HOST_CONTROLS.md`](../scripts/HOST_CONTROLS.md).

## FACT-05 · Product name

- **Fact:** The product is **Acthelm**, with the tagline **Agents work. You steer.**
  The founder approved the name, target repository `Seerxo/acthelm`, and CLI name
  `acthelm` on 2026-11-01.
- **Consequence for agents:** use Acthelm in product-facing text. Repository identity
  migration is a separate operation; see [DEC-009](operations/DECISIONS.md#dec-009--acthelm-product-name).
