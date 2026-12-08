@echo off
rem Fetch latest refs, pull every local branch that tracks a remote branch, then run the
rem grade scraper and agenda scraper for each franchise.
rem Branches are only fast-forwarded: nothing is merged, rebased or overwritten. A branch
rem that has diverged from its remote, or would clash with uncommitted changes, is left
rem as it is and reported.
rem A failure in one franchise does not stop the rest; failures are listed at the end.

call "%~dp0_bootstrap.bat" || exit /b 1

setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0.."

set "FRANCHISES=57 103 6 8 11 15 16 60 110 20 108 19 24 28 49 74 75 86 27 87 90 92"
set "FAILED="
set "NOT_PULLED="

echo ===== git fetch --all --prune =====
call git fetch --all --prune
if !errorlevel! neq 0 echo [WARN] git fetch failed, continuing with local code.

echo.
echo ===== git pull: fast-forward local branches =====
set "CURRENT="
for /f "delims=" %%C in ('git branch --show-current') do set "CURRENT=%%C"
for /f "tokens=1,2 delims=:" %%A in ('git for-each-ref "--format=%%(refname:short):%%(upstream:short)" refs/heads') do (
  if not "%%B"=="" (
    call git rev-parse --verify -q "%%B" >nul
    if !errorlevel! neq 0 (
      echo [SKIP] %%A: remote branch %%B no longer exists
    ) else (
      call git merge-base --is-ancestor "%%B" "%%A"
      if !errorlevel! equ 0 (
        echo [OK]   %%A: nothing to pull from %%B
      ) else (
        if "%%A"=="!CURRENT!" (
          call git merge --ff-only -q "%%B"
        ) else (
          call git fetch -q . "%%B:%%A"
        )
        if !errorlevel! equ 0 (
          echo [PULL] %%A: fast-forwarded to %%B
        ) else (
          echo [WARN] %%A: could not fast-forward to %%B, left as it is
          set "NOT_PULLED=!NOT_PULLED! %%A"
        )
      )
    )
  )
)

for %%F in (%FRANCHISES%) do (
  echo.
  echo ===== Franchise %%F: runner =====
  call uv run -m scraper.runner --franchise-id %%F
  if !errorlevel! neq 0 (
    echo [ERROR] runner failed for franchise %%F
    set "FAILED=!FAILED! runner:%%F"
  )

  echo.
  echo ===== Franchise %%F: agenda =====
  call uv run -m scraper.agenda --franchise-id %%F
  if !errorlevel! neq 0 (
    echo [ERROR] agenda failed for franchise %%F
    set "FAILED=!FAILED! agenda:%%F"
  )
)

echo.
if defined NOT_PULLED echo [WARN] Branches not pulled:!NOT_PULLED!
if defined FAILED (
  echo Finished with failures:!FAILED!
  exit /b 1
)

echo All franchises finished successfully.
exit /b 0
