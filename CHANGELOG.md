# Changelog

## 0.1.0 (2026-12-20)


### ⚠ BREAKING CHANGES

* the REST API field `expires_at` on tasks is now `due_at`, and tasks and lists are no longer deleted after a while, so the `BELLTOWER_*_RETENTION_MINUTES` settings are gone. Apps that send tasks to Bell Tower need updating. Run `python manage.py migrate` and add `python manage.py collectstatic --noinput` to the build.

### Features

* projects, sections, pagers and the new Bell Tower design ([e915527](https://github.com/Collert/belltower/commit/e9155278954193775244768bbee53f7e94bc73a1))

## Changelog

Release Please adds each new release at the top of this file, from the `feat:` and `fix:` commits since the last one.
