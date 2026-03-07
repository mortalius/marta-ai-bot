Deploy the bot to Railway with CalVer tagging.

## Steps

1. **Check for uncommitted changes**: Run `git status`. If there are uncommitted changes, commit them automatically with a reasonable message. Only ask the user if something looks suspicious (secrets, `.env` files, credentials, unexpected binary files).

2. **Create a release tag (CalVer)**:
   - Find the latest existing tag: `git tag --sort=-creatordate | head -5`
   - Propose the next tag in CalVer format: `YYYY.MM.DD` (today's date). If a tag for today already exists, append a sequence number: `YYYY.MM.DD.2`, `YYYY.MM.DD.3`, etc.
   - Run `/marta-changelog` logic: gather commits since the last tag, generate a short user-facing changelog (Russian, casual, emoji bullets -- see marta-changelog.md for format rules).
   - **IMPORTANT**: Changelog is user-oriented. Include ONLY changes visible/relevant to the end user (new features, behavior changes, bug fixes they'd notice). Do NOT include: internal docs updates, test changes, README rewrites, code refactoring, backlog/CI/tooling changes, or anything the user can't see, configure, or be affected by.
   - Create the tag: `git tag -a <tag> -m "<changelog text>"`

3. **Check if env vars changed**:
   - Compare `.env.prod` with `.env.prod.deployed` (snapshot of last synced env).
   - If `.env.prod.deployed` does not exist, treat ALL variables in `.env.prod` as new (first deploy or lost state) and sync them all.
   - If both files exist, diff them. Quick method:
     ```
     grep -v '^\s*#' .env.prod | grep -v '^\s*$' | sort > /tmp/env_prod.txt
     grep -v '^\s*#' .env.prod.deployed | grep -v '^\s*$' | sort > /tmp/env_deployed.txt
     diff /tmp/env_prod.txt /tmp/env_deployed.txt
     ```
     This strips comments/blanks and shows added/changed/removed keys.
   - If there are differences, show a summary (added, changed, removed keys) and sync to Railway:
     ```
     railway variable set KEY1=VALUE1 KEY2=VALUE2 --skip-deploys
     ```
     For removed variables: `railway variable delete KEY --skip-deploys`
   - After successful sync, copy `.env.prod` -> `.env.prod.deployed` to update the snapshot.
   - If no differences, skip this step silently.

4. **Build, push image, and redeploy**:
   ```
   just deploy-railway
   ```
   This builds the Docker image, pushes to registry, and triggers `railway redeploy`.

5. **Report**: Show the result (success/failure), the tag name, and the changelog.

## Notes

- CalVer format: `YYYY.MM.DD` (e.g., `2026.03.03`), with `.N` suffix for same-day releases
- `just deploy-railway` = `docker build` -> `docker push` -> `railway redeploy -y`
- To update env vars without redeploying: `railway variable set KEY=VALUE --skip-deploys`
- To only redeploy (no rebuild): `railway redeploy -y`
- Tags are annotated (`-a`) with the changelog as the message
- Do NOT push tags or commits to remote -- only local tag + deploy
