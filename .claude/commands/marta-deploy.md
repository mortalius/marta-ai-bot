Deploy the bot to Railway with CalVer tagging.

## Steps

1. **Check for uncommitted changes**: Run `git status`. If there are uncommitted changes, warn the user and ask whether to commit first. Do NOT proceed with uncommitted changes.

2. **Create a release tag (CalVer)**:
   - Find the latest existing tag: `git tag --sort=-creatordate | head -5`
   - Propose the next tag in CalVer format: `YYYY.MM.DD` (today's date). If a tag for today already exists, append a sequence number: `YYYY.MM.DD.2`, `YYYY.MM.DD.3`, etc.
   - Run `/marta-changelog` logic: gather commits since the last tag, generate a short user-facing changelog (Russian, casual, emoji bullets — see marta-changelog.md for format rules).
   - Show the proposed tag and changelog to the user, ask for confirmation.
   - Create the tag: `git tag -a <tag> -m "<changelog text>"`

3. **Check if env vars changed**: Run `git diff <previous-tag>..HEAD -- .env.prod`. If env vars were added/changed/removed, show the diff and sync them to Railway:
   ```
   railway variable set KEY1=VALUE1 KEY2=VALUE2 --skip-deploys
   ```

4. **Build, push image, and redeploy**:
   ```
   just deploy-railway
   ```
   This builds the Docker image, pushes to registry, and triggers `railway redeploy`.

5. **Report**: Show the result (success/failure), the tag name, and the changelog.

## Notes

- CalVer format: `YYYY.MM.DD` (e.g., `2026.03.03`), with `.N` suffix for same-day releases
- `just deploy-railway` = `docker build` → `docker push` → `railway redeploy -y`
- To update env vars without redeploying: `railway variable set KEY=VALUE --skip-deploys`
- To only redeploy (no rebuild): `railway redeploy -y`
- Tags are annotated (`-a`) with the changelog as the message
- Do NOT push tags or commits to remote — only local tag + deploy
