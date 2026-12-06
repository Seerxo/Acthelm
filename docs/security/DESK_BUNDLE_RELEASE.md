# Desk bundle in releases

The Desk SPA ships as source. The release images build it: the Dockerfile's `desk` stage runs `npm ci` (every
package verified against the integrity hashes in `desk/package-lock.json`) and `npm run build` on `desk/`, and the
`api` stage copies `app/static` from that stage only. `.dockerignore` keeps the checked-in `app/static` (and local
`desk/node_modules`, `desk/dist`) out of the build context, so those bytes are never built into an image or served.

The checked-in generated assets are not the production artifact.
Source changes do not require committing regenerated `app/static` files.
The six committed asset blobs remain frozen by
`test_the_committed_static_copy_is_frozen`.
A deliberate refresh requires updating the pinned blobs in the same reviewed
change. Committed asset changes remain in independent review scope.

Frontend CI requires installation, build, tests and lint.
The mandatory hosted `tests/test_desk_image_bundle.py` gate verifies that
the API image serves the files produced by the Docker Desk build stage.

The release remains bound to the reviewed source SHA, image inputs and
immutable image IDs. This does not assert byte-for-byte reproducibility
across independent builds.

## What the release gateway reviews

The ordinary release diff from the running release (`git_release_diff` with `diff_scope`): the whole tree, which
contains the `desk/` sources, `package-lock.json` and the Dockerfile that builds them. Nothing is excluded or
replaced by a header, and no rebuild evidence is required: what the image runs is built from exactly the reviewed
sources at the reviewed commit.

`desk` and `.dockerignore` are in `DEPLOY_PATHS` and in the deploy driver's `PATHS` (pinned equal by a test), so
both are part of the payload digest and the image inputs; a change to either is a new build.

## Limits

- The founder-signed policy auto-releases only low-risk paths (`docs/*` today), so a `desk/` change still needs
  the founder's signature in addition to the independent review.
- The image build runs `npm run build` (agent-written `vite.config.ts` and the locked npm packages) on the build
  host, the same trust the CI frontend build already has; it never runs in the production containers.
- The node base image is pinned by digest in the Dockerfile; bump tag and digest together.
