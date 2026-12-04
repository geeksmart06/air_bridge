# Update AirBridge

## Get the latest version

On **every** Mac, inside the project folder:

```bash
git pull && make setup
```

**You should see** `git pull` list changed files, or say `Already up to date.` Then `make setup` ends with a line like `Installed … packages` or `Checked 44 packages`.

`make setup` matters: it installs any package versions that changed with the code. Restart AirBridge afterwards.

If `git pull` says your local changes would be overwritten, you've edited files in the project. To throw those edits away and match GitHub exactly:

```bash
git stash
```

(`git stash` keeps a copy; `git stash pop` brings the edits back.)

## Check that every Mac runs the same version

Run this on each Mac:

```bash
git log -1 --oneline
```

The first word (the commit, for example `309b3d9`) must be the same everywhere. For the full comparison of Python and package versions, run `make doctor` on each Mac. See [Second device](SECOND_DEVICE.md#2-put-both-macs-on-the-same-version).

AirBridge also checks this itself. If two connected Macs run different commits, it shows `version mismatch with <callsign>: … vs …`. Each side's version is also in diagnostics (press ⌘⇧D).

## Go back to a release

Releases are git tags, such as `v0.1.0`. To list them:

```bash
git fetch --tags && git tag
```

To switch to one (here `v0.1.0`, replace it with the tag you want):

```bash
git checkout v0.1.0 && make setup
```

Git will say you're in a "detached HEAD" state. That's normal: you're looking at a fixed release. Do the same on the other Mac, so both match.

To go back to the latest version:

```bash
git checkout main && git pull && make setup
```

Your messages, contacts and identity aren't affected by any of this. They live outside the project folder.
