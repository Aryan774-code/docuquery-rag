# Deployment guide

This guide describes how the fictional Harbor service is released. It exists
only as sample data for docuquery.

## Release schedule

Releases go out every Tuesday at 10:00 UTC. A release is skipped when the
previous one is still being rolled back. Hotfixes can ship on any day but need
approval from the on-call engineer.

## Rollback

To roll back a release, run `harbor release rollback` with the version tag of
the last healthy build. A rollback takes about four minutes because each
region is drained before the old build is restored. Database migrations are
not reverted automatically, so check the migration notes before rolling back.

## Environments

There are three environments: dev, staging and production. Staging mirrors
production settings but uses a smaller database. Every change must run in
staging for at least one hour before it is promoted to production.
