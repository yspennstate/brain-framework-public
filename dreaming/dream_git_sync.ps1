# dream_git_sync.ps1 - bring the brain repo's local main up to the advertised push main before the nightly
# persist commits, so the exact-SHA push cannot be rejected as a non-fast-forward. Dot-sourced by run_dream.ps1.
# Pure ASCII (ascii_lint). Never force-pushes, never autostashes, never rewrites what is already on the remote.
#
# Why (2026-09-20): every dream from 09-19 19:30 to 09-20 11:30 logged pushed=False and its three consolidation
# commits stayed local while origin/main moved 28 commits ahead through waking sessions' worktree pushes; the
# push's stderr went to Out-Null, so the log never said why, and the brain on GitHub was a day stale.
#
# Sync-LocalMainToAdvertised -Repo <path> -PushUrl <url> -Oid <sha> -MemoryDir <live memory dir> -Log <scriptblock>
#   $true  : local HEAD contains the advertised main (nothing to do, fast-forwarded, or rebased cleanly)
#   $false : could not bring main up; the caller logs and keeps tonight's commit LOCAL ONLY (hook_liveness reports it)
# The rebase runs in a DETACHED TEMPORARY WORKTREE, so the shared checkout is never left mid-rebase. A conflict
# under the memory mirror is resolved with the LIVE memory file (the mirror's truth); any other conflict aborts.
# The checkout then moves with `git reset --keep`, which refuses to touch a locally modified tracked file, so a
# waking session's uncommitted edit is never overwritten. Untracked files that are byte-identical to the incoming
# tracked version (a session pushed from a worktree and left its copy here) are removed first so the move can land.
# Put parked copies back one at a time; one failure never stops the rest (2026-09-24: a top-level file has no parent
# directory, and the unguarded New-Item threw out of the function after the copy had been removed). Returns the paths
# that could not be put back, whose bytes then stay in the park directory.
function Restore-ParkedCopies {
    param([string[]] $Paths, [string] $ParkDir)
    $failed = @()
    foreach ($p in $Paths) {
        try {
            $parent = Split-Path -Parent $p
            if ($parent) { New-Item -ItemType Directory -Force -Path $parent -ErrorAction Stop | Out-Null }
            Copy-Item -LiteralPath (Join-Path $ParkDir $p) -Destination $p -Force -ErrorAction Stop
        } catch { $failed += $p }
    }
    return $failed
}

# 2026-11-15: put the copies the sync moved aside (the "dropped" identical untracked copies) back where they were.
# The local bytes win over whatever the move wrote: a copy rewritten after its hash was read is the newer work.
# Returns the paths that could not be put back; their bytes stay in the drop directory, which is removed only
# when it holds no file.
function Restore-DroppedCopies {
    param([string[]] $Paths, [string] $DropDir)
    $failed = @()
    foreach ($p in $Paths) {
        try {
            $src = Join-Path $DropDir $p
            if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { continue }
            $parent = Split-Path -Parent $p
            if ($parent) { New-Item -ItemType Directory -Force -Path $parent -ErrorAction Stop | Out-Null }
            if (Test-Path -LiteralPath $p) {
                Copy-Item -LiteralPath $src -Destination $p -Force -ErrorAction Stop
                Remove-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue
            } else {
                Move-Item -LiteralPath $src -Destination $p -ErrorAction Stop
            }
        } catch { $failed += $p }
    }
    if ($failed.Count -eq 0 -and (Test-Path -LiteralPath $DropDir)) {
        $left = @(Get-ChildItem -LiteralPath $DropDir -Recurse -File -Force -ErrorAction SilentlyContinue)
        if ($left.Count -eq 0) { Remove-Item -LiteralPath $DropDir -Recurse -Force -ErrorAction SilentlyContinue }
    }
    return $failed
}

# 2026-11-13: commits made in the shared checkout after the sync read HEAD. Returns a table: Ok, Head (HEAD now),
# Target (the given target with those commits replayed onto it), Count, Why. It writes git objects only: the checkout,
# the index and every ref stay as they are. Ok with Count 0 means main is still where the sync read it.
function Add-LateLocalCommits {
    param([string] $Repo, [string] $Old, [string] $Target, [string] $MemoryDir = '', [string] $MirrorPrefix = '')
    $res = @{ Ok = $true; Head = $Old; Target = $Target; Count = 0; Why = '' }
    $now = [string](@(& git -C $Repo rev-parse HEAD 2>$null) | Select-Object -Last 1)
    if ($now -notmatch '^[0-9a-f]{40}$') {
        $res.Ok = $false
        $res.Why = 'HEAD could not be read again before the move'
        return $res
    }
    if ($now -eq $Old) { return $res }
    & git -C $Repo merge-base --is-ancestor $Old $now 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $res.Ok = $false
        $res.Why = "main went from $($Old.Substring(0,7)) to $($now.Substring(0,7)) during the sync and the new head is not built on the old one"
        return $res
    }
    $n = [string](@(& git -C $Repo --no-lazy-fetch rev-list --count "$Old..$now" 2>$null) | Select-Object -Last 1)
    if ($n -notmatch '^[0-9]+$' -or [int]$n -lt 1) {
        $res.Ok = $false
        $res.Why = "main went from $($Old.Substring(0,7)) to $($now.Substring(0,7)) during the sync and the commits between them could not be counted"
        return $res
    }
    $dir = $PSScriptRoot
    if (-not $dir) { $dir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    $helper = Join-Path $dir 'dream_tree_replay.py'
    if (-not (Test-Path -LiteralPath $helper)) {
        $res.Ok = $false
        $res.Why = "$n commit(s) were made here during the sync and dream_tree_replay.py is missing, so they could not be carried onto the new head"
        return $res
    }
    $savedSince = $env:DREAM_REPLAY_SINCE
    $savedTip = $env:DREAM_REPLAY_HEAD
    $hOut = @()
    $hRc = 1
    try {
        $env:DREAM_REPLAY_SINCE = $Old
        $env:DREAM_REPLAY_HEAD = $now
        $hArgs = @($helper, $Repo, $Target)
        if ($MemoryDir -ne '') { $hArgs += @($MemoryDir, $MirrorPrefix) }
        $hOut = @(& python -s @hArgs 2>&1)
        $hRc = $LASTEXITCODE
    } finally {
        $env:DREAM_REPLAY_SINCE = $savedSince
        $env:DREAM_REPLAY_HEAD = $savedTip
    }
    $cand = [string]($hOut | Select-Object -Last 1)
    if ($hRc -ne 0 -or $cand -notmatch '^[0-9a-f]{40}$') {
        $res.Ok = $false
        $res.Why = "$n commit(s) were made here during the sync and their replay onto the new head declined (exit $hRc): $cand"
        return $res
    }
    $res.Head = $now
    $res.Target = $cand
    $res.Count = [int]$n
    return $res
}

function Get-SyncFacts {
    # 2026-09-25: one helper call (dream_sync_facts.py, four git calls in all) answers for every incoming path whether it
    # exists here, whether it is tracked, its local blob id and its blob id in the target. The loops below used to start
    # two or three git processes per path: the 03:30 dream of 09-25 spent 34 minutes on 1,141 incoming paths, and live
    # memory files moved on in that window. Returns $null on any failure, and the loops then make their per-file calls
    # exactly as before; a path missing from the answer is handled the same way.
    param([string] $Repo, [string[]] $Paths, [string] $Target)
    $map = New-Object System.Collections.Hashtable ([StringComparer]::Ordinal)
    if ($Paths.Count -eq 0) { return $map }
    $dir = $PSScriptRoot
    if (-not $dir) { $dir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    $helper = Join-Path $dir 'dream_sync_facts.py'
    if (-not (Test-Path -LiteralPath $helper)) { return $null }
    $stem = Join-Path ([System.IO.Path]::GetTempPath()) ("dream_sync_facts_" + $PID + "_" + (Get-Date -Format 'HHmmssfff'))
    $inFile = $stem + '.in'
    $outFile = $stem + '.tsv'
    try {
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllLines($inFile, [string[]]$Paths, $utf8)
        $null = & python -s $helper $Repo $Target $inFile $outFile 2>$null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $outFile)) { return $null }
        foreach ($line in [System.IO.File]::ReadAllLines($outFile, $utf8)) {
            $c = $line.Split("`t")
            if ($c.Count -ne 5) { return $null }
            $map[$c[0]] = [pscustomobject]@{ Exists = ($c[1] -eq '1'); Tracked = ($c[2] -eq '1'); Local = $c[3]; Incoming = $c[4] }
        }
        return $map
    } catch {
        return $null
    } finally {
        Remove-Item -LiteralPath $inFile -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
    }
}

function Set-IndexToTarget {
    # 2026-09-25: set the index entry of each listed path to the target's own entry (dream_sync_index.py stage) so that
    # `git reset --keep` keeps the file where it is. The sync used to delete untracked copies of incoming files and park
    # edited ones for the move, and a job reading them in those minutes failed (05:3x 25 Sep, memory
    # the_dreams_git_sync_empties_pushed_campaign_files_for_minutes_2026_09_25). Returns @{ Staged = set of paths staged;
    # Undo = file for Undo-IndexToTarget }, or $null when the helper is missing or fails - then nothing was changed and the
    # caller handles every path the old way. A path the helper leaves out (a deletion, a submodule) gets the old way too.
    param([string] $Repo, [string] $Old, [string] $Target, [string[]] $Paths)
    $staged = New-Object System.Collections.Hashtable ([StringComparer]::Ordinal)
    if ($Paths.Count -eq 0) { return [pscustomobject]@{ Staged = $staged; Undo = '' } }
    $dir = $PSScriptRoot
    if (-not $dir) { $dir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    $helper = Join-Path $dir 'dream_sync_index.py'
    if (-not (Test-Path -LiteralPath $helper)) { return $null }
    $stem = Join-Path ([System.IO.Path]::GetTempPath()) ("dream_sync_index_" + $PID + "_" + (Get-Date -Format 'HHmmssfff'))
    $inFile = $stem + '.in'
    $outFile = $stem + '.staged'
    $undoFile = $stem + '.undo'
    try {
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllLines($inFile, [string[]]$Paths, $utf8)
        # 2026-11-15: the helper failed once without a word (02:55, 3,055 copies went the old way). It is tried twice,
        # a few seconds apart (another git process holding the index is the usual cause), and its last error line is
        # kept in $script:DreamSyncStageNote for the caller's log.
        $script:DreamSyncStageNote = ''
        $errFile = $stem + '.err'
        $okStage = $false
        for ($try = 1; $try -le 2; $try++) {
            $null = & python -s $helper stage $Repo $Old $Target $inFile $outFile $undoFile 2>$errFile
            $code = $LASTEXITCODE
            if ($code -eq 0 -and (Test-Path -LiteralPath $outFile)) { $okStage = $true; break }
            $why = ''
            if (Test-Path -LiteralPath $errFile) {
                $why = [string](@(Get-Content -LiteralPath $errFile -ErrorAction SilentlyContinue | Where-Object { "$_" -match 'Error|fatal|error:' }) | Select-Object -Last 1)
            }
            if ($why.Length -gt 240) { $why = $why.Substring(0, 240) }
            $script:DreamSyncStageNote = "exit $code on try $try" + $(if ($why) { ': ' + $why.Trim() } else { '' })
            # a failure after the index was written still leaves an undo file; put the index back before the next step
            if (Test-Path -LiteralPath $undoFile) {
                $null = & python -s $helper undo $Repo $undoFile 2>$null
                Remove-Item -LiteralPath $undoFile -Force -ErrorAction SilentlyContinue
            }
            Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
            if ($try -lt 2) { Start-Sleep -Seconds 4 }
        }
        Remove-Item -LiteralPath $errFile -Force -ErrorAction SilentlyContinue
        if (-not $okStage) { return $null }
        $script:DreamSyncStageNote = ''
        foreach ($line in [System.IO.File]::ReadAllLines($outFile, $utf8)) { if ($line -ne '') { $staged[$line] = $true } }
        return [pscustomobject]@{ Staged = $staged; Undo = $undoFile }
    } catch {
        return $null
    } finally {
        Remove-Item -LiteralPath $inFile -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
    }
}

function Undo-IndexToTarget {
    # Puts back the index entries Set-IndexToTarget changed (the move was refused). Returns $true on success.
    param([string] $Repo, $Staging)
    if ($null -eq $Staging -or "$($Staging.Undo)" -eq '' -or $Staging.Staged.Count -eq 0) { return $true }
    $dir = $PSScriptRoot
    if (-not $dir) { $dir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    $null = & python -s (Join-Path $dir 'dream_sync_index.py') undo $Repo $Staging.Undo 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Remove-IndexUndoFile {
    param($Staging)
    if ($null -ne $Staging -and "$($Staging.Undo)" -ne '') {
        Remove-Item -LiteralPath $Staging.Undo -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath ($Staging.Undo + '.skip') -Force -ErrorAction SilentlyContinue
    }
}

function Set-IndexAbsentToTarget {
    # 2026-11-10: index the incoming files this computer does not hold at the target's entry, marked skip-worktree
    # (dream_sync_index.py absent), so that `git reset --keep` writes none of them. The other computers push their
    # outputs to this repository and AI outputs leave this computer once they are on GitHub (owner, 9 Nov); on 10 Nov a
    # move from the stale local main would have downloaded and written 171,063 such files. Files under
    # 01_ai_consciousness/ and top-level files are left to the ordinary checkout. Returns @{ Staged; Undo } like
    # Set-IndexToTarget (Undo-IndexToTarget and Remove-IndexUndoFile take it), or $null when the helper is missing or
    # fails - then nothing was changed.
    param([string] $Repo, [string] $Old, [string] $Target)
    $staged = New-Object System.Collections.Hashtable ([StringComparer]::Ordinal)
    $dir = $PSScriptRoot
    if (-not $dir) { $dir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    $helper = Join-Path $dir 'dream_sync_index.py'
    if (-not (Test-Path -LiteralPath $helper)) { return $null }
    $stem = Join-Path ([System.IO.Path]::GetTempPath()) ("dream_sync_absent_" + $PID + "_" + (Get-Date -Format 'HHmmssfff'))
    $outFile = $stem + '.staged'
    $undoFile = $stem + '.undo'
    try {
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $null = & python -s $helper absent $Repo $Old $Target $outFile $undoFile 2>$null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $outFile)) {
            if (Test-Path -LiteralPath $undoFile) { $null = & python -s $helper undo $Repo $undoFile 2>$null }
            Remove-Item -LiteralPath $undoFile -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath ($undoFile + '.skip') -Force -ErrorAction SilentlyContinue
            return $null
        }
        foreach ($line in [System.IO.File]::ReadAllLines($outFile, $utf8)) { if ($line -ne '') { $staged[$line] = $true } }
        return [pscustomobject]@{ Staged = $staged; Undo = $undoFile }
    } catch {
        return $null
    } finally {
        Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
    }
}

function Invoke-DreamBoundedFetch {
    # 2026-12-02: the persist fetch of main had no time limit. Dream 20261201_023030 waited about 13 h
    # on the fetch's connectivity check (git rev-list --objects ... --not --all) while dream.lock was held, so no later
    # dream could run. Same fetch as before, now stopped after TimeoutSec; the whole child tree is killed by PID, never
    # by name. LASTEXITCODE is the fetch's exit code, or 124 on a timeout, so the callers' failure branches are unchanged.
    # The bound is 6 h (env DREAM_FETCH_TIMEOUT_S overrides): the 30 Nov persist took 6.5 h from start to a successful
    # sync, so a healthy fetch here can run for hours; 6 h still ends a stuck one before the next dream (8 h cadence).
    # A timeout means no push that night; the dream itself goes on and the next cycle retries.
    param(
        [Parameter(Mandatory = $true)][string] $Repo,
        [Parameter(Mandatory = $true)][string] $PushUrl,
        [int] $TimeoutSec = 0
    )
    if ($TimeoutSec -le 0) {
        $TimeoutSec = 21600
        if ($env:DREAM_FETCH_TIMEOUT_S -match '^[0-9]+$' -and [int]$env:DREAM_FETCH_TIMEOUT_S -gt 0) { $TimeoutSec = [int]$env:DREAM_FETCH_TIMEOUT_S }
    }
    $out = [System.IO.Path]::GetTempFileName(); $err = [System.IO.Path]::GetTempFileName()
    $gitArgs = @('-C', $Repo, 'fetch', '-q', '--no-tags', '--', $PushUrl, '+refs/heads/main:refs/remotes/dream-sync/main')
    $text = ''
    try {
        $p = Start-Process -FilePath 'git' -ArgumentList $gitArgs -NoNewWindow -PassThru `
            -RedirectStandardOutput $out -RedirectStandardError $err
        $null = $p.Handle  # cache the handle now, or ExitCode reads back empty after the wait (Windows PowerShell 5.1)
        if (-not $p.WaitForExit($TimeoutSec * 1000)) {
            & taskkill /PID $p.Id /T /F 2>$null | Out-Null
            $global:LASTEXITCODE = 124
            $text = "fetch of main exceeded $TimeoutSec s and was stopped"
        } else {
            $p.WaitForExit()
            $global:LASTEXITCODE = $p.ExitCode
            $raw = Get-Content -LiteralPath $err -Raw -ErrorAction SilentlyContinue
            if ($raw) { $text = [string]$raw }
        }
    } catch {
        $global:LASTEXITCODE = 1
        $text = "fetch of main could not start: " + $_.Exception.Message
    } finally {
        Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue
    }
    return @($text.Trim())
}

function Confirm-CommitInClone {
    # 2026-11-13: make sure a commit GitHub advertised is in this clone BEFORE any range or ancestry check names it.
    # The clone is partial (blob:none). A plain git command that names a commit the clone lacks asks the server for that
    # one id with no negotiation, and the server answers with every commit and tree of history: one more pack of about
    # 100 MB each time (38 of them on 10-12 Nov). The push step read the advertised main and handed it to the secret
    # scanner as the base of its range; main moves about once a minute, so the id was usually newer than anything
    # fetched, and the download that followed also made the scan refuse itself ("repository identity changed").
    # An ordinary fetch negotiates and brings only what is new. Returns $true when the commit is here.
    param(
        [Parameter(Mandatory = $true)][string] $Repo,
        [Parameter(Mandatory = $true)][string] $PushUrl,
        [Parameter(Mandatory = $true)][string] $Oid,
        [scriptblock] $Logger = { param($m) Write-Host $m }
    )
    if ($Oid -notmatch '^[0-9a-f]{40}$') { return $false }
    & git -C $Repo --no-lazy-fetch cat-file -e "$Oid^{commit}" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { return $true }
    $global:LASTEXITCODE = 199
    $fetchOut = @(Invoke-DreamBoundedFetch -Repo $Repo -PushUrl $PushUrl)
    if ($global:LASTEXITCODE -ne 0) {
        & $Logger ("persist: the advertised main " + $Oid.Substring(0, 7) + " is not in this clone and the fetch failed: " + (($fetchOut | Select-Object -Last 1 | ForEach-Object { "$_" }) -join ' '))
        return $false
    }
    & git -C $Repo --no-lazy-fetch cat-file -e "$Oid^{commit}" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        & $Logger ("persist: fetched the advertised main " + $Oid.Substring(0, 7) + " (it was not in this clone yet)")
        return $true
    }
    & $Logger ("persist: the advertised main " + $Oid.Substring(0, 7) + " is still not in this clone after a fetch; checks that name it will refuse")
    return $false
}

function Push-WithResync {
    # 2026-09-25: push an exact, certified commit to main; when the push is refused as a non-fast-forward (main moved
    # after the certification's last check), bring the local commits onto the newly advertised main with
    # Sync-LocalMainToAdvertised, certify the new exact range with $Certify, and push that commit. Pushing the same commit
    # again cannot succeed: the 09-25 nap certified 9cc3fe9 at 13:5x, main moved within the minute, and all three plain
    # retries were refused, leaving the commit local. Returns @{ Pushed; Commit; Base }. $GetAdvertised returns an object
    # with Oid and PushUrl (or $null); $Certify takes a range 'base..commit' and returns $true only when it scans clean.
    param(
        [Parameter(Mandatory = $true)][string] $Repo,
        [Parameter(Mandatory = $true)][string] $PushUrl,
        [Parameter(Mandatory = $true)][string] $CommitSha,
        [Parameter(Mandatory = $true)][string] $BaseOid,
        [Parameter(Mandatory = $true)][scriptblock] $GetAdvertised,
        [Parameter(Mandatory = $true)][scriptblock] $Certify,
        [string] $MemoryDir = '',
        [int] $Attempts = 3,
        [int] $SleepSeconds = 20,
        [scriptblock] $Logger = { param($m) Write-Host $m }
    )
    # 2026-09-28 (account03/B06 r55, R51-B06-PUSH-WITH-RESYNC-UNLEASED-REWIND-38): every attempt is leased to the base the
    # range was certified against. Unleased, a remote rewound after the last check (main moved from A back to its parent
    # R) took B as a fast-forward and published A, which no scan had covered. A lease refused by a moved main goes through
    # the refresh, re-sync and re-certify below, and the retry is leased to the new base. A matching lease would also let
    # a non-fast-forward through, so the commit must descend from its base before anything is sent.
    # 2026-10-14: a commit that does not descend from its certified base now takes the same re-sync as a refused push.
    # run_dream.ps1 syncs onto the advertised main, then stages, scans and commits (several minutes), then reads the
    # advertised main again and certifies the range from THAT main. When a peer pushed in between, the commit sat on the
    # older main and the check below blocked it outright: eight October dreams (3, 4, 5 twice, 6, 10, 12 and 13 Oct)
    # logged "does not descend from its certified base" and left the night's commit local. The guard is unchanged: nothing
    # is sent until the re-synced commit descends from the base it is leased to and that exact range has certified clean.
    # With no attempt left the commit is still blocked as before (test_push_with_resync_lease.py, STALE arms).
    # 2026-11-10: when every attempt is used up and the pair (base, commit) in hand is a certified one, the commit goes
    # out through Publish-ViaBranchMerge (a side branch that the server merges into main). $certified is false only
    # between a re-sync and the certification of the re-synced range.
    $sha = $CommitSha
    $baseOid = $BaseOid
    $certified = $true
    for ($try = 1; $try -le $Attempts; $try++) {
        $stale = $false
        $resync = $false
        & git -C $Repo --no-lazy-fetch merge-base --is-ancestor $baseOid $sha 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            if ($try -ge $Attempts) { & $Logger ("PUSH BLOCKED: " + $sha.Substring(0, 7) + " does not descend from its certified base " + $baseOid.Substring(0, 7)); break }
            & $Logger ("persist: " + $sha.Substring(0, 7) + " does not descend from its certified base " + $baseOid.Substring(0, 7) + " (main moved after the sync); re-syncing before any push")
            $stale = $true
            $resync = $true
        } else {
            $global:LASTEXITCODE = 199
            $out = @(& git -C $Repo -c push.followTags=false -c push.recurseSubmodules=no push --no-follow-tags --no-tags --recurse-submodules=no "--force-with-lease=refs/heads/main:$baseOid" -- $PushUrl "${sha}:refs/heads/main" 2>&1)
            $code = $global:LASTEXITCODE
            if ($code -eq 0) {
                $back = [string](@(& git -C $Repo ls-remote -- $PushUrl refs/heads/main 2>$null) | Select-Object -Last 1)
                if (-not $back.StartsWith($sha)) { & $Logger ("persist: pushed " + $sha.Substring(0, 7) + "; the remote main now reads " + $back) }
                return [pscustomobject]@{ Pushed = $true; Commit = $sha; Base = $baseOid }
            }
            $said = (($out | Select-Object -Last 2 | ForEach-Object { "$_" }) -join ' | ')
            & $Logger ("persist: push attempt $try exited $code; git said: " + $said)
            $all = (($out | ForEach-Object { "$_" }) -join ' ')
            $resync = ($try -lt $Attempts -and $all -match 'non-fast-forward|fetch first|stale info|\[rejected\]|failed to push some refs')
        }
        if ($resync) {
            $adv = & $GetAdvertised
            # A refused push re-syncs only onto a main that moved; a stale base re-syncs onto whatever main is advertised
            # now, which may be the certified base itself.
            $advOk = ($null -ne $adv -and "$($adv.Oid)" -match '^[0-9a-f]{40}$' -and "$($adv.PushUrl)" -ceq $PushUrl)
            if ($stale -and -not $advOk) { & $Logger "persist: the advertised main is unreadable or its endpoint changed; not re-syncing" }
            if ($advOk -and ($stale -or "$($adv.Oid)" -cne $baseOid)) {
                $ok = $false
                Push-Location $Repo
                try { $ok = Sync-LocalMainToAdvertised -Repo $Repo -PushUrl $PushUrl -Oid $adv.Oid -MemoryDir $MemoryDir -Logger $Logger } finally { Pop-Location }
                if (-not $ok) { & $Logger "persist: main moved and the re-sync failed; the commit stays local for the next cycle"; break }
                $newSha = [string](@(& git -C $Repo rev-parse HEAD 2>$null) | Select-Object -Last 1)
                if ($newSha -notmatch '^[0-9a-f]{40}$') { & $Logger "persist: HEAD unreadable after the re-sync"; break }
                & git -C $Repo --no-lazy-fetch merge-base --is-ancestor $adv.Oid $newSha 2>$null | Out-Null
                if ($LASTEXITCODE -ne 0) { & $Logger "persist: the re-synced HEAD does not contain the advertised main; not pushing"; break }
                if ($newSha -ceq $adv.Oid) { & $Logger "persist: after the re-sync nothing is left to push (the changes are already on main)"; return [pscustomobject]@{ Pushed = $true; Commit = $newSha; Base = $adv.Oid } }
                # From here the local commit IS the re-synced one, pushed or not (the old one is off the branch).
                $sha = $newSha
                $baseOid = [string]$adv.Oid
                $certified = $false
                $certOut = @(& $Certify "$baseOid..$sha")
                if (-not ($certOut.Count -gt 0 -and $certOut[-1] -is [bool] -and $certOut[-1])) { & $Logger ("PUSH BLOCKED: the re-synced range did not certify clean; " + $sha.Substring(0, 7) + " stays local"); break }
                $certified = $true
                & $Logger ("persist: main moved to " + $baseOid.Substring(0, 7) + "; re-synced and re-certified " + $sha.Substring(0, 7) + ", pushing again")
                continue
            }
        }
        if ($try -lt $Attempts -and $SleepSeconds -gt 0) { Start-Sleep -Seconds $SleepSeconds }
    }
    if ($certified -and (Get-Command Publish-ViaBranchMerge -CommandType Function -ErrorAction SilentlyContinue)) {
        $bm = Publish-ViaBranchMerge -Repo $Repo -PushUrl $PushUrl -CommitSha $sha -BaseOid $baseOid -Logger $Logger
        if ($bm.Pushed) { return [pscustomobject]@{ Pushed = $true; Commit = $sha; Base = $baseOid; Merge = $bm.Merge } }
    }
    return [pscustomobject]@{ Pushed = $false; Commit = $sha; Base = $baseOid }
}

function Publish-ViaBranchMerge {
    # 2026-11-10: the way out when main moves faster than one sync, scan and push can finish. On 10 Nov the scheduled
    # tasks pushed 3 to 15 commits to main in nearly every minute for hours; a pass takes three minutes or more, so four
    # passes in a row ended with "main moved since the sync" and no dream of the ten before had pushed. Here the certified
    # commit is pushed to a side branch (a new ref, so no race) and the server merges that branch into main in one step
    # (merge_branch_api.py). Nothing is forced and main is never written by this machine.
    # What the merge adds to main is the commits reachable from $CommitSha and not from main. That set lies inside the
    # certified range $BaseOid..$CommitSha as long as main still contains $BaseOid, so that is checked twice: here on a
    # fresh fetch before the side branch is pushed, and by the merge tool on the server just before the merge. A main
    # rewound below the base (the 28 Sep case) is refused both times. A conflict (exit 3) leaves the commit local.
    # DREAM_BRANCH_MERGE=0 turns the route off. DREAM_MERGE_TOOL names another merge tool (the fixture's, which merges
    # on a local bare remote); without it only a github.com push URL takes this route.
    param(
        [Parameter(Mandatory = $true)][string] $Repo,
        [Parameter(Mandatory = $true)][string] $PushUrl,
        [Parameter(Mandatory = $true)][string] $CommitSha,
        [Parameter(Mandatory = $true)][string] $BaseOid,
        [scriptblock] $Logger = { param($m) Write-Host $m }
    )
    $no = [pscustomobject]@{ Pushed = $false; Merge = ''; Branch = '' }
    if ("$env:DREAM_BRANCH_MERGE" -eq '0') { return $no }
    if ($CommitSha -notmatch '^[0-9a-f]{40}$' -or $BaseOid -notmatch '^[0-9a-f]{40}$') { return $no }
    $tool = "$env:DREAM_MERGE_TOOL"
    $slug = ''
    if ($PushUrl -match 'github\.com[:/]+([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(\.git)?/?$') { $slug = $Matches[1] }
    if (-not $tool) {
        if (-not $slug) { return $no }
        $tool = Join-Path $PSScriptRoot 'merge_branch_api.py'
    } elseif (-not $slug) { $slug = $PushUrl }
    if (-not (Test-Path -LiteralPath $tool)) { & $Logger "persist: the branch merge tool is missing; the commit stays local"; return $no }
    $global:LASTEXITCODE = 199
    $fetchOut = @(Invoke-DreamBoundedFetch -Repo $Repo -PushUrl $PushUrl)
    if ($global:LASTEXITCODE -ne 0) { & $Logger ("persist: branch merge not tried, the fetch of main failed: " + (($fetchOut | Select-Object -Last 1 | ForEach-Object { "$_" }) -join ' ')); return $no }
    $tip = [string](@(& git -C $Repo rev-parse refs/remotes/dream-sync/main 2>$null) | Select-Object -Last 1)
    if ($tip -notmatch '^[0-9a-f]{40}$') { & $Logger "persist: branch merge not tried, the fetched main is unreadable"; return $no }
    & git -C $Repo --no-lazy-fetch merge-base --is-ancestor $BaseOid $tip 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { & $Logger ("persist: the server's main " + $tip.Substring(0, 7) + " does not contain the certified base " + $BaseOid.Substring(0, 7) + "; no branch merge"); return $no }
    & git -C $Repo --no-lazy-fetch merge-base --is-ancestor $CommitSha $tip 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { & $Logger ("persist: the server's main already contains " + $CommitSha.Substring(0, 7)); return [pscustomobject]@{ Pushed = $true; Merge = ''; Branch = '' } }
    # 2026-11-10 (second fix): GitHub answered status 500 to the merge of 28b1488, a 6,475-file dream commit whose parent
    # was about 2,100 commits behind main (12:55). So the three-way merge is made HERE, from the object database alone:
    # merge-tree writes the merged tree and commit-tree makes a merge commit whose first parent is the fetched main and
    # whose second is the certified commit. The server then merges a branch that already contains main as fetched, which
    # is small work. What main gains is the same merge the server would have made, so the certification argument above
    # is unchanged. A conflict here is a conflict there: the commit stays local and the log names the paths.
    $head = $CommitSha
    & git -C $Repo --no-lazy-fetch merge-base --is-ancestor $tip $CommitSha 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        $global:LASTEXITCODE = 199
        $mt = @(& git -C $Repo merge-tree --write-tree --name-only --no-messages $tip $CommitSha 2>&1 | ForEach-Object { "$_" })
        $mtRc = $global:LASTEXITCODE
        $tree = if ($mt.Count -gt 0) { $mt[0].Trim() } else { '' }
        if ($mtRc -eq 1) {
            # A conflict only in the generated brain views and the memory mirror resolves to MAIN's side: the views are
            # rebuilt from the memories by the next build, and a memory file main already holds is either the live file
            # (10 Nov: two of four) or older than the live file, which the next memory sync pushes. Taking main's side adds
            # no line the scan did not see. A conflict anywhere else leaves the commit local.
            $paths = @($mt | Select-Object -Skip 1 | ForEach-Object { $_.Trim() } | Where-Object { $_ } | Sort-Object -Unique)
            $other = @($paths | Where-Object { $_ -notmatch '^01_ai_consciousness/(brain|claude/memory)/[^/]+$' })
            if ($paths.Count -eq 0 -or $other.Count -gt 0 -or $tree -notmatch '^[0-9a-f]{40}$') {
                & $Logger ("persist: branch merge not tried, " + $CommitSha.Substring(0, 7) + " conflicts with main " + $tip.Substring(0, 7) + " in " + $paths.Count + " path(s): " + ((@($other) + @($paths) | Select-Object -First 4) -join ', ') + "; the commit stays local")
                return $no
            }
            $idx = [System.IO.Path]::GetTempFileName()
            $oldIdx = $env:GIT_INDEX_FILE
            $resolved = ''
            try {
                $env:GIT_INDEX_FILE = $idx
                & git -C $Repo read-tree $tree 2>$null | Out-Null
                $ok = ($LASTEXITCODE -eq 0)
                foreach ($p in $paths) {
                    if (-not $ok) { break }
                    $ent = [string](@(& git -C $Repo ls-tree $tip -- $p 2>$null) | Select-Object -First 1)
                    if ($ent -match '^(\d{6}) blob ([0-9a-f]{40})\t') {
                        & git -C $Repo update-index --add --cacheinfo "$($Matches[1]),$($Matches[2]),$p" 2>$null | Out-Null
                    } else {
                        & git -C $Repo update-index --force-remove -- $p 2>$null | Out-Null
                    }
                    $ok = ($LASTEXITCODE -eq 0)
                }
                # --missing-ok: the brain clone is a partial clone, and a plain write-tree fetched every blob of main the
                # clone lacks (76,554 objects, 14+ minutes on 10 Nov). Those blobs are main's own; the push never sends them.
                if ($ok) { $resolved = [string](@(& git -C $Repo write-tree --missing-ok 2>$null) | Select-Object -Last 1) }
            } finally {
                if ($null -eq $oldIdx) { Remove-Item Env:GIT_INDEX_FILE -ErrorAction SilentlyContinue } else { $env:GIT_INDEX_FILE = $oldIdx }
                Remove-Item -LiteralPath $idx -Force -ErrorAction SilentlyContinue
            }
            if ($resolved -notmatch '^[0-9a-f]{40}$') { & $Logger "persist: branch merge not tried, resolving the view/memory conflicts to main's side failed"; return $no }
            & $Logger ("persist: " + $paths.Count + " conflicted view/memory path(s) take main's version (" + (($paths | Select-Object -First 3) -join ', ') + ")")
            $tree = $resolved
            $mtRc = 0
        }
        if ($mtRc -ne 0 -or $tree -notmatch '^[0-9a-f]{40}$') { & $Logger ("persist: branch merge not tried, merge-tree exited " + $mtRc + ": " + (($mt | Select-Object -Last 1) -join ' ')); return $no }
        $global:LASTEXITCODE = 199
        $made = [string](@(& git -C $Repo commit-tree $tree -p $tip -p $CommitSha -m ("Merge dream commit " + $CommitSha.Substring(0, 7) + " onto main " + $tip.Substring(0, 7)) 2>$null) | Select-Object -Last 1)
        if ($global:LASTEXITCODE -ne 0 -or $made -notmatch '^[0-9a-f]{40}$') { & $Logger "persist: branch merge not tried, commit-tree failed on the merged tree"; return $no }
        & $Logger ("persist: merged " + $CommitSha.Substring(0, 7) + " onto main " + $tip.Substring(0, 7) + " locally as " + $made.Substring(0, 7) + " before the side branch")
        $head = $made
    }
    $branch = 'dream-sync-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + $CommitSha.Substring(0, 7)
    $global:LASTEXITCODE = 199
    $pushOut = @(& git -C $Repo -c push.followTags=false -c push.recurseSubmodules=no push --no-follow-tags --no-tags --recurse-submodules=no -- $PushUrl "${head}:refs/heads/$branch" 2>&1)
    if ($global:LASTEXITCODE -ne 0) { & $Logger ("persist: the side branch push exited " + $global:LASTEXITCODE + "; git said: " + (($pushOut | Select-Object -Last 2 | ForEach-Object { "$_" }) -join ' | ')); return $no }
    $msgFile = [System.IO.Path]::GetTempFileName()
    $merge = ''
    $code = 199
    try {
        [System.IO.File]::WriteAllText($msgFile, "Merge the dream sync branch $branch (main moved during every push attempt)`n", (New-Object System.Text.ASCIIEncoding))
        $global:LASTEXITCODE = 199
        $toolOut = @(& python -s $tool $slug $branch $head $msgFile $BaseOid 2>&1)
        $code = $global:LASTEXITCODE
        $said = (($toolOut | Select-Object -Last 2 | ForEach-Object { "$_" }) -join ' | ')
        if ($said -match 'merge commit ([0-9a-f]{40})') { $merge = $Matches[1] }
    } catch {
        $said = "the merge tool threw: $($_.Exception.Message)"
    } finally {
        Remove-Item -LiteralPath $msgFile -Force -ErrorAction SilentlyContinue
    }
    # The side branch is done either way: merged, its commits are held by main; refused, the commit stays local and the
    # next cycle makes a new branch. A branch that could not be deleted is harmless and is named in the log.
    $null = @(& git -C $Repo push -q -- $PushUrl ":refs/heads/$branch" 2>&1)
    $left = if ($LASTEXITCODE -eq 0) { '' } else { " (side branch $branch could not be deleted)" }
    if ($code -eq 0) {
        & $Logger ("persist: main moved during every push attempt; " + $CommitSha.Substring(0, 7) + " went out through side branch $branch and the server merged it: " + $said + $left)
        return [pscustomobject]@{ Pushed = $true; Merge = $merge; Branch = $branch }
    }
    $why = if ($code -eq 3) { 'the merge conflicts with main' } else { "the merge tool exited $code" }
    & $Logger ("persist: branch merge refused, $why; the commit stays local for the next cycle: " + $said + $left)
    return $no
}

function Clear-StaleIndexLock {
    # A git that dies mid-write leaves .git/index.lock behind, and every later index write in the clone exits 128
    # ("Unable to create ... index.lock: File exists"). 2026-11-10: git.exe crashed (0xc0000005) at 08:08:03 during a
    # checkout move and left a 0-byte lock stamped 08:07:53; the rule this replaces asked for "no git process alive on
    # the machine", and a credential helper hung since 8 Nov plus other sessions' fetches kept that false, so the
    # lock would have blocked every persist. The lock is judged on its own evidence instead:
    #   1. it is older than MinAgeMinutes;
    #   2. nobody holds it open (git keeps the lock file open while it writes; an exclusive open fails then);
    #   3. no git process that started before the lock was born is still alive, helpers that never write an index
    #      (credential, remote-https, fsmonitor) not counted. Past MaxAgeMinutes rule 3 is waived: no index write
    #      keeps its lock closed for an hour.
    # The lock is set aside by rename, never deleted. Returns Present / Cleared / Reason / SetAside.
    param(
        [Parameter(Mandatory = $true)][string] $Repo,
        [int] $MinAgeMinutes = 10,
        [int] $MaxAgeMinutes = 60,
        [scriptblock] $Logger = { param($m) Write-Host $m }
    )
    $r = [pscustomobject]@{ Present = $false; Cleared = $false; Reason = 'no lock'; SetAside = '' }
    $lock = Join-Path $Repo '.git\index.lock'
    if (-not (Test-Path -LiteralPath $lock)) { return $r }
    $r.Present = $true
    try {
        $fi = Get-Item -LiteralPath $lock -Force
        $born = $fi.LastWriteTime
        if ($fi.CreationTime -gt $born) { $born = $fi.CreationTime }
        $ageMin = ((Get-Date) - $born).TotalMinutes
        if ($ageMin -lt $MinAgeMinutes) {
            $r.Reason = ('lock is {0:N1} min old, under {1}' -f $ageMin, $MinAgeMinutes)
            & $Logger ("index lock: present, " + $r.Reason + "; left alone")
            return $r
        }
        try {
            $fs = [IO.File]::Open($lock, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
            $fs.Close()
        } catch {
            $r.Reason = 'a process holds the lock open'
            & $Logger ('index lock: present, {0:N0} min old, but {1}; left alone' -f $ageMin, $r.Reason)
            return $r
        }
        $elders = @()
        if ($ageMin -lt $MaxAgeMinutes) {
            foreach ($p in @(Get-Process -Name git -ErrorAction SilentlyContinue)) {
                $st = $null
                try { $st = $p.StartTime } catch { $st = $null }
                if ($null -eq $st -or $st -gt $born.AddSeconds(5)) { continue }
                $cl = ''
                try { $cl = [string] (Get-CimInstance Win32_Process -Filter ("ProcessId=" + $p.Id) -ErrorAction Stop).CommandLine } catch { $cl = '' }
                if ($cl -match 'credential|remote-https|fsmonitor') { continue }
                $elders += $p.Id
            }
        }
        if ($elders.Count -gt 0) {
            $r.Reason = ('a git process older than the lock is alive (pid {0})' -f ($elders -join ', '))
            & $Logger ('index lock: present, {0:N0} min old, but {1}; left alone' -f $ageMin, $r.Reason)
            return $r
        }
        $aside = $lock + '.stale_removed_' + (Get-Date -Format 'yyyyMMdd_HHmmss')
        Move-Item -LiteralPath $lock -Destination $aside -ErrorAction Stop
        $r.Cleared = $true
        $r.SetAside = $aside
        $r.Reason = ('stale: {0:N0} min old, not held open, no older git process' -f $ageMin)
        & $Logger ('index lock: set aside a STALE .git/index.lock ({0:N0} min old, not held open, no older git process alive) -> {1}' -f $ageMin, (Split-Path $aside -Leaf))
    } catch {
        $r.Reason = 'check failed: ' + $_.Exception.Message
        & $Logger ("index lock: could not judge or set aside the lock: " + $_.Exception.Message)
    }
    return $r
}

function Clear-SkipMarkOnPresentFiles {
    # 2026-11-13: an index entry marked "not held on this computer" (skip-worktree, set by Set-IndexAbsentToTarget)
    # whose file has since appeared on disk makes `git reset --keep` refuse the whole move ("Entry ... not uptodate.
    # Cannot merge."), and git diff / git status never list it, so the parking rules below never see it. Three such
    # files kept every night's commit local from 10 to 13 Nov. dream_sync_index.py present clears the mark on every
    # such entry; the file is then an ordinary tracked file. Returns how many marks were cleared, or -1 when the helper
    # is missing or failed (then nothing was changed).
    param([string] $Repo)
    $dir = $PSScriptRoot
    if (-not $dir) { $dir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    $helper = Join-Path $dir 'dream_sync_index.py'
    if (-not (Test-Path -LiteralPath $helper)) { return -1 }
    $outFile = Join-Path ([System.IO.Path]::GetTempPath()) ("dream_sync_present_" + $PID + "_" + (Get-Date -Format 'HHmmssfff') + '.tsv')
    try {
        $utf8 = New-Object System.Text.UTF8Encoding($false)
        $null = & python -s $helper present $Repo $outFile 2>$null
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $outFile)) { return -1 }
        $n = 0
        foreach ($line in [System.IO.File]::ReadAllLines($outFile, $utf8)) { if ($line -ne '') { $n++ } }
        return $n
    } catch {
        return -1
    } finally {
        Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
    }
}

function Sync-LocalMainToAdvertised {
    param(
        [Parameter(Mandatory = $true)][string] $Repo,
        [Parameter(Mandatory = $true)][string] $PushUrl,
        [Parameter(Mandatory = $true)][string] $Oid,
        [string] $MemoryDir = '',
        [string] $MirrorPrefix = '01_ai_consciousness/claude/memory/',
        [hashtable] $LiveMirrors = $null,
        [string] $MachineryPrefix = '12_cognitive_architecture/dreaming/',
        [string] $MachineryDir = '',
        [string] $MovieSentinelDir = '',
        # The paths the persist commit stages (run_dream.ps1 $ownedPaths). An edited file OUTSIDE them is carried across
        # the move at its local bytes; one inside them still blocks the move when it is neither safe nor a kept mirror.
        [string[]] $OwnedPrefixes = @('01_ai_consciousness/brain/', '01_ai_consciousness/claude/memory/'),
        [scriptblock] $Logger = { param($m) Write-Host $m }
    )
    if ($MachineryDir -eq '') { $MachineryDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
    if ($MovieSentinelDir -eq '') { $MovieSentinelDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\movie_sentinel' }
    # Single-file mirrors of live runtime files (repo path -> live file), as manifests/build_tools/build_master.ps1 maps
    # them. The two instruction files are the mirrors that blocked the 09-23 moves.
    if ($null -eq $LiveMirrors) {
        $homeDir = [Environment]::GetFolderPath('UserProfile')
        $LiveMirrors = @{
            '01_ai_consciousness/claude/CLAUDE.md' = (Join-Path $homeDir '.claude\CLAUDE.md')
            '01_ai_consciousness/codex/AGENTS.md'  = (Join-Path $homeDir '.codex\AGENTS.md')
        }
    }
    # OTHER MIRRORS (2026-09-24): paths outside the memory corpus that copy a live file. A rebase conflict on one of them
    # is resolved only when the live file equals one side (ours or theirs), so no third version is ever written; the same
    # table goes to dream_tree_replay.py through DREAM_SYNC_MIRRORS. From 06:12 to 17:0x on 09-24 a conflict on the
    # movie_sentinel hook mirror held eight commits local (memory the_dreams_sync_refused_edited_copies_... fourth instance).
    $OtherMirrorDirs = @{}
    $OtherMirrorDirs[$MachineryPrefix] = $MachineryDir
    $OtherMirrorDirs['01_ai_consciousness/claude/movie_sentinel/'] = $MovieSentinelDir
    $mirrorJson = @{ prefixes = $OtherMirrorDirs; files = $LiveMirrors } | ConvertTo-Json -Compress -Depth 4
    $savedMirrorsEnv = $env:DREAM_SYNC_MIRRORS
    $env:DREAM_SYNC_MIRRORS = $mirrorJson
    if ($Oid -notmatch '^[0-9a-f]{40}$') { & $Logger "sync: advertised oid is not a sha ($Oid); skipping"; $env:DREAM_SYNC_MIRRORS = $savedMirrorsEnv; return $true }
    # A lock left by a dead git would refuse the move below; a live one is left alone and the move says so.
    try { [void] (Clear-StaleIndexLock -Repo $Repo -Logger $Logger) } catch {}
    Push-Location $Repo
    try {
        # --no-lazy-fetch (10 Nov 2026): in this partial clone a probe on a commit we lack downloads its whole history
        & git --no-lazy-fetch merge-base --is-ancestor $Oid HEAD 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return $true }
        & git --no-lazy-fetch cat-file -e "$Oid^{commit}" 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            $global:LASTEXITCODE = 199
            $fetchOut = @(Invoke-DreamBoundedFetch -Repo $Repo -PushUrl $PushUrl)
            if ($LASTEXITCODE -ne 0) {
                & $Logger ("sync: fetch of the advertised main failed: " + (($fetchOut | ForEach-Object { "$_" }) -join ' | '))
                return $false
            }
            & git --no-lazy-fetch cat-file -e "$Oid^{commit}" 2>$null | Out-Null
            if ($LASTEXITCODE -ne 0) { & $Logger "sync: advertised oid $Oid still absent after fetch"; return $false }
        }
        $ahead = [string](@(& git --no-lazy-fetch rev-list --count "$Oid..HEAD" 2>$null) | Select-Object -Last 1)
        $behind = [string](@(& git --no-lazy-fetch rev-list --count "HEAD..$Oid" 2>$null) | Select-Object -Last 1)
        $old = [string](@(& git rev-parse HEAD 2>$null) | Select-Object -Last 1)
        $target = $Oid
        $rounds = 0
        if ($ahead -ne '0') {
            $newHead = ''
            # FAST PATH (2026-09-23): replay the local commits with git merge-tree, from the object database alone - no
            # worktree and no checkout. The worktree below checks out every file of the repo (about 244,000); on this
            # disk-bound machine the 09-23 22:46 sync spent more than 15 minutes creating it to replay one commit.
            # dream_tree_replay.py exits 3 on any conflict, merge commit, signed or re-encoded commit, and the worktree
            # rebase below then runs exactly as before.
            $replayDir = $PSScriptRoot
            if (-not $replayDir) { $replayDir = Join-Path ([Environment]::GetFolderPath('UserProfile')) '.claude\dreaming' }
            $replay = Join-Path $replayDir 'dream_tree_replay.py'
            if (Test-Path -LiteralPath $replay) {
                # memory-mirror conflicts are resolved from the live memory file, as the worktree rebase below does
                # (2026-09-24). Windows PowerShell drops an empty native argument, so the pair is passed only when set.
                $trArgs = @($replay, $Repo, $Oid)
                if ($MemoryDir -ne '') { $trArgs += @($MemoryDir, $MirrorPrefix) }
                $trOut = @(& python -s @trArgs 2>&1)
                $trRc = $LASTEXITCODE
                $cand = [string]($trOut | Select-Object -Last 1)
                if ($trRc -eq 0 -and $cand -match '^[0-9a-f]{40}$') {
                    $newHead = $cand
                    $trNote = (($trOut | Select-Object -SkipLast 1 | ForEach-Object { "$_" }) -join ' | ')
                    if ($trNote -ne '') { $trNote = "; " + $trNote }
                    & $Logger "sync: replayed $ahead local commit(s) onto the advertised main with merge-tree (no worktree)$trNote"
                } else {
                    & $Logger ("sync: merge-tree replay declined (exit $trRc): " + $cand + "; using the worktree rebase")
                }
            }
          if ($newHead -eq '') {
            $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("dream_sync_" + (Get-Date -Format 'yyyyMMdd_HHmmss') + "_" + $PID)
            # DISK GATE (2026-10-21): the worktree is a full checkout, about 13 GB. The 04:29 sync of 21 Oct wrote it onto
            # a C: with 24 GB free while the film fleet was writing too, and C: fell to 4.7 GB by 06:55. Below 40 GB free
            # the sync is skipped: the commit stays local and the next cycle retries, as for any failed sync.
            try {
                $tmpDrive = [System.IO.Path]::GetPathRoot($tmp)
                $freeGb = [math]::Floor((New-Object System.IO.DriveInfo($tmpDrive)).AvailableFreeSpace / 1GB)
                if ($freeGb -lt 40) {
                    & $Logger "sync: skipped the worktree rebase - $tmpDrive has $freeGb GB free and the checkout needs about 13 GB (gate 40 GB); the commit stays local"
                    return $false
                }
            } catch { & $Logger "sync: could not read free space ($($_.Exception.Message)); skipping the worktree rebase"; return $false }
            # FILE GATE (2026-11-04): the checkout writes every tracked file. At 356,131 files the 4 Nov
            # 09:21 sync's reset wrote 36,869 of them in three hours (about 3 a second on this disk), so the dream sat
            # in it for a day; and the commit it was replaying (0c0657b9d3, every night since 30 Oct) conflicts on a
            # mirror whose live file matches neither side, so the rebase would have aborted at the end anyway. Above
            # the cap the worktree rebase is skipped like the disk gate above: the commit stays local and lands by the
            # GitHub API (memory the_brain_repo_outgrew_git_pushes_every_landing_goes_by_the_api_gist_2026_11_02).
            # Override with DREAM_SYNC_MAX_CHECKOUT_FILES.
            try {
                $maxFiles = 150000
                if ("$env:DREAM_SYNC_MAX_CHECKOUT_FILES" -match '^\d+$') { $maxFiles = [int]$env:DREAM_SYNC_MAX_CHECKOUT_FILES }
                $nFiles = @(& git ls-files 2>$null).Count
                if ($nFiles -gt $maxFiles) {
                    & $Logger "sync: skipped the worktree rebase - the repo tracks $nFiles files and a full checkout takes hours on this disk (cap $maxFiles); the commit stays local"
                    return $false
                }
            } catch { & $Logger "sync: could not count tracked files ($($_.Exception.Message)); skipping the worktree rebase"; return $false }
            & git worktree add --detach -q $tmp HEAD 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) { & $Logger "sync: could not create the temporary worktree"; return $false }
            $savedEditor = $env:GIT_EDITOR
            try {
                $env:GIT_EDITOR = 'true'
                Push-Location $tmp
                try {
                    $rbOut = @(& git -c rebase.autoStash=false -c core.editor=true rebase $Oid 2>&1)
                    $rc = $LASTEXITCODE
                    while ($rc -ne 0 -and $rounds -lt 60) {
                        $rounds++
                        $conflicts = @(& git diff --name-only --diff-filter=U 2>$null | Where-Object { "$_" -ne '' })
                        if ($conflicts.Count -eq 0) {
                            # A stop with nothing conflicted may be skipped only when the replayed commit has nothing
                            # staged, i.e. it became empty against the advertised main. Any other stop - a missing
                            # committer identity, a hook, a lock - leaves the commit's changes staged, and --skip would
                            # drop the local commit without a word (2026-09-23: a fixture with no identity lost its only
                            # commit this way and the move then carried main past it). Abort and keep it local instead.
                            & git diff --cached --quiet 2>$null | Out-Null
                            if ($LASTEXITCODE -ne 0) {
                                & git rebase --abort 2>&1 | Out-Null
                                & $Logger ("sync: rebase stopped with no conflict but with changes staged, so it is not an empty commit; aborted rather than skipped, tonight's commit stays LOCAL ONLY: " + (($rbOut | Select-Object -Last 3 | ForEach-Object { "$_" }) -join ' | '))
                                return $false
                            }
                            $rbOut = @(& git -c core.editor=true rebase --skip 2>&1)
                            $rc = $LASTEXITCODE
                            continue
                        }
                        foreach ($p in $conflicts) {
                            $resolved = $false
                            $why = 'not a mirror path'
                            if ($MemoryDir -ne '' -and $p.StartsWith($MirrorPrefix)) {
                                $why = 'a memory mirror with no live file'
                                $live = Join-Path $MemoryDir ($p.Substring($MirrorPrefix.Length).Replace('/', '\'))
                                if (Test-Path -LiteralPath $live) {
                                    Copy-Item -LiteralPath $live -Destination $p -Force
                                    $resolved = $true
                                }
                            }
                            if (-not $resolved -and $p -notmatch '(^|/)\.\.(/|$)') {
                                # another mirror: take the live file only when it is byte-identical to one side
                                $liveOther = $null
                                if ($LiveMirrors.ContainsKey($p)) { $liveOther = $LiveMirrors[$p] }
                                else {
                                    foreach ($pre in $OtherMirrorDirs.Keys) {
                                        if ($p.StartsWith($pre)) { $liveOther = Join-Path $OtherMirrorDirs[$pre] ($p.Substring($pre.Length).Replace('/', '\')); break }
                                    }
                                }
                                if ($liveOther) { $why = 'a mirror with no live file' }
                                if ($liveOther -and (Test-Path -LiteralPath $liveOther)) {
                                    $why = 'a mirror whose live file matches neither side'
                                    $liveSha = [string](@(& git hash-object --path $p -- $liveOther 2>$null) | Select-Object -Last 1)
                                    $oursSha = [string](@(& git rev-parse -q --verify ":2:$p" 2>$null) | Select-Object -Last 1)
                                    $theirsSha = [string](@(& git rev-parse -q --verify ":3:$p" 2>$null) | Select-Object -Last 1)
                                    if ($liveSha -match '^[0-9a-f]{40}$' -and ($liveSha -eq $oursSha -or $liveSha -eq $theirsSha)) {
                                        Copy-Item -LiteralPath $liveOther -Destination $p -Force
                                        & $Logger "sync: resolved the mirror conflict on $p with its live file (equal to one side)"
                                        $resolved = $true
                                    }
                                }
                            }
                            # 2026-10-06, the same two rules as dream_tree_replay.py (fifth instance in memory
                            # the_dreams_sync_refused_edited_copies_and_could_skip_a_commit_2026_09_23): a dream view under
                            # 01_ai_consciousness/brain/ takes the replayed local commit's side (every dream rebuilds them),
                            # and any other path takes the base's side when the shared checkout's own copy already holds
                            # exactly those bytes. A copy equal to the local side, or to neither, still aborts.
                            if (-not $resolved -and $liveOther -eq $null -and $p.StartsWith('01_ai_consciousness/brain/') -and $p -notmatch '(^|/)\.\.(/|$)') {
                                & git checkout --theirs -- $p 2>&1 | Out-Null
                                if ($LASTEXITCODE -eq 0) {
                                    & $Logger "sync: resolved the generated-view conflict on $p with the local commit's regeneration"
                                    $resolved = $true
                                } else { $why = 'a generated view the local commit deleted' }
                            }
                            if (-not $resolved -and $liveOther -eq $null -and $p -notmatch '(^|/)\.\.(/|$)') {
                                $cc = Join-Path $Repo ($p.Replace('/', '\'))
                                if (Test-Path -LiteralPath $cc -PathType Leaf) {
                                    $ccSha = [string](@(& git hash-object --path $p -- $cc 2>$null) | Select-Object -Last 1)
                                    $baseSha = [string](@(& git rev-parse -q --verify ":2:$p" 2>$null) | Select-Object -Last 1)
                                    if ($ccSha -match '^[0-9a-f]{40}$' -and $ccSha -eq $baseSha) {
                                        Copy-Item -LiteralPath $cc -Destination $p -Force
                                        & $Logger "sync: resolved the conflict on $p to the new base, whose bytes the shared checkout already holds"
                                        $resolved = $true
                                    } else {
                                        & $Logger "sync: the shared checkout's copy of $p is not the new base's version, so the checkout rule does not apply"
                                    }
                                }
                            }
                            if (-not $resolved) {
                                & git rebase --abort 2>&1 | Out-Null
                                & $Logger "sync: rebase of $ahead local commit(s) onto the advertised main conflicted on $p ($why); tonight's commit stays LOCAL ONLY until a session rebases by hand"
                                return $false
                            }
                            & git add -- $p 2>&1 | Out-Null
                        }
                        $rbOut = @(& git -c core.editor=true rebase --continue 2>&1)
                        $rc = $LASTEXITCODE
                    }
                    if ($rc -ne 0) {
                        & git rebase --abort 2>&1 | Out-Null
                        & $Logger ("sync: rebase did not finish: " + (($rbOut | Select-Object -Last 3 | ForEach-Object { "$_" }) -join ' | '))
                        return $false
                    }
                    $newHead = [string](@(& git rev-parse HEAD 2>$null) | Select-Object -Last 1)
                } finally { Pop-Location }
            } finally {
                $env:GIT_EDITOR = $savedEditor
                & git worktree remove --force $tmp 2>&1 | Out-Null
            }
          }
            if ($newHead -notmatch '^[0-9a-f]{40}$') { & $Logger "sync: rebased head unreadable"; return $false }
            $target = $newHead
        }
        # 2026-11-13: sessions commit in this checkout while the replay above runs (on 13 Nov it ran from before 06:02 to
        # 06:17, for 121 commits). $target was built from the HEAD read before it, so a commit made meanwhile is not in
        # it, and the move below took three such commits off main at 06:21 and put their files back. They are replayed
        # onto $target here, and HEAD is read once more just before the move.
        $lateTotal = 0
        for ($cuRound = 0; $cuRound -lt 5; $cuRound++) {
            $cuRes = Add-LateLocalCommits -Repo $Repo -Old $old -Target $target -MemoryDir $MemoryDir -MirrorPrefix $MirrorPrefix
            if (-not $cuRes.Ok) {
                & $Logger ("sync: " + $cuRes.Why + "; nothing in the checkout was changed, main stays where it is and the next cycle retries")
                return $false
            }
            if ($cuRes.Count -eq 0) { break }
            & $Logger ("sync: " + $cuRes.Count + " commit(s) were made here while the sync was replaying (" + $old.Substring(0,7) + " -> " + $cuRes.Head.Substring(0,7) + "); replayed onto the new head as well")
            $old = $cuRes.Head
            $target = $cuRes.Target
            $lateTotal += $cuRes.Count
        }
        # untracked local copies that are byte-identical to the incoming tracked file block the move. Since 2026-09-25 they
        # are indexed in place at the incoming entry (Set-IndexToTarget below) and never deleted; one the helper cannot
        # stage is dropped as before, and the move writes it back.
        # 2026-11-13: files the index marks as not held here but that are on disk lose the mark first, so the facts and
        # the parking rules below see them as the tracked files they are (Clear-SkipMarkOnPresentFiles).
        $unmarked = Clear-SkipMarkOnPresentFiles -Repo $Repo
        if ($unmarked -gt 0) {
            & $Logger "sync: $unmarked file(s) the index marked as not held on this computer are on disk; the mark was cleared so the move handles them as tracked files"
        } elseif ($unmarked -lt 0) {
            & $Logger "sync: could not check for files on disk that the index marks as not held here (helper missing or failed); such a file refuses the move"
        }
        $incoming = @(& git diff --name-only $old $target 2>$null | Where-Object { "$_" -ne '' })
        $facts = Get-SyncFacts -Repo $Repo -Paths $incoming -Target $target
        $factNote = 'per-file git calls'
        if ($null -ne $facts) { $factNote = 'batched facts' }
        # 2026-11-10: how many incoming files this computer does not hold (-1 = not counted). They are indexed without
        # being written just before the move (Set-IndexAbsentToTarget); if that fails and there are many, the move would
        # download them all, and the sync declines instead.
        $absentCount = -1
        if ($null -ne $facts) {
            $absentCount = 0
            foreach ($p in $incoming) { $f = $facts[$p]; if ($null -ne $f -and -not $f.Exists -and -not $f.Tracked) { $absentCount++ } }
        } else {
            # the facts helper is missing or failed: count the incoming paths with no file here (an upper bound, since
            # a path the target deletes is counted too), and stop once the count is past the limit the move allows
            $absentCount = 0
            foreach ($p in $incoming) {
                if (-not (Test-Path -LiteralPath $p)) { $absentCount++; if ($absentCount -gt 5000) { break } }
            }
        }
        $dropped = 0
        $droppedPaths = @()
        $untrackedDiffer = @()
        foreach ($p in $incoming) {
            $f = $null
            if ($null -ne $facts) { $f = $facts[$p] }
            if ($null -ne $f) {
                if (-not $f.Exists -or $f.Tracked) { continue }
                $localHash = [string]$f.Local
                $incomingHash = [string]$f.Incoming
            } else {
                if (-not (Test-Path -LiteralPath $p)) { continue }
                & git ls-files --error-unmatch -- $p 2>$null | Out-Null
                if ($LASTEXITCODE -eq 0) { continue }
                $localHash = [string](@(& git hash-object -- $p 2>$null) | Select-Object -Last 1)
                $incomingHash = [string](@(& git rev-parse "${target}:$p" 2>$null) | Select-Object -Last 1)
            }
            if ($localHash -ne '' -and $localHash -eq $incomingHash) {
                $droppedPaths += $p
                $dropped++
            } elseif (Test-Path -LiteralPath $p -PathType Leaf) {
                $untrackedDiffer += $p
            }
        }
        # TRACKED files edited here block `reset --keep` too, even when the edit IS the incoming change: a session that
        # pushes from a private index or a worktree leaves the pushed copy in this checkout, modified against a HEAD that
        # is behind. 2026-09-23: 36 such files refused the 05:11 and 12:35 moves; 34 held the incoming bytes exactly and
        # the other 2 were mirrors whose live source equals the incoming version. Such a file is parked (copied aside)
        # and put back to HEAD, so the move writes the same bytes; a memory mirror whose live memory file equals the
        # incoming version is parked the same way (the rebase above trusts the live file for mirrors), and so is a
        # single-file mirror in $LiveMirrors (the CLAUDE.md and codex AGENTS.md copies were the 2). Any other edited
        # file still blocks the move, as before, and a refused move copies every parked file back exactly.
        # 2026-09-24: two more kinds are carried across the move instead of blocking it, because their local bytes are the
        # ones to keep and nothing is lost. (1) A mirror whose checkout copy equals its live source - a memory, a
        # single-file mirror, a flat machinery mirror under $MachineryPrefix - holds the authoritative bytes (the rebase
        # above resolves mirror conflicts the same way): it is parked, the move writes the incoming version, and the live
        # bytes go back on top for the persist commit. (2) An untracked copy that differs from the incoming file is parked
        # and put back after the move with exactly the bytes the session left, now shown as an edit of the tracked file.
        # Any other edited tracked file still blocks the move, and a refused move now names what git refused. The 09-23
        # 19:30 dream's move (00:19 on 09-24) was refused by ten files: seven memory mirrors the dream had itself copied
        # from the live memories at 22:46 (newer than the incoming versions), one machinery mirror and two campaign files
        # pushed after the sync's target was fetched, 90 minutes earlier.
        $incomingSet = @{}
        foreach ($p in $incoming) { $incomingSet[$p] = $true }
        $editedHere = @(& git diff --name-only HEAD 2>$null | Where-Object { "$_" -ne '' })
        $parkDir = Join-Path ([System.IO.Path]::GetTempPath()) ("dream_sync_park_" + $PID + "_" + (Get-Date -Format 'HHmmss'))
        $parked = @()
        $keepLocal = @()
        $keptOther = @()
        $refreshed = @()
        $untrackedParked = @()
        $trackedCand = @()
        foreach ($p in $editedHere) {
            if (-not $incomingSet.ContainsKey($p)) { continue }
            if (-not (Test-Path -LiteralPath $p)) { continue }
            $f = $null
            if ($null -ne $facts) { $f = $facts[$p] }
            if ($null -ne $f -and [string]$f.Local -ne '') {
                $localHash = [string]$f.Local
                $incomingHash = [string]$f.Incoming
            } else {
                $localHash = [string](@(& git hash-object -- $p 2>$null) | Select-Object -Last 1)
                $incomingHash = [string](@(& git rev-parse "${target}:$p" 2>$null) | Select-Object -Last 1)
            }
            $safe = ($localHash -ne '' -and $localHash -eq $incomingHash)
            $keep = $false
            $live = ''
            if ($MemoryDir -and $p.StartsWith($MirrorPrefix)) { $live = Join-Path $MemoryDir ($p.Substring($MirrorPrefix.Length)) }
            elseif ($LiveMirrors.ContainsKey($p)) { $live = [string]$LiveMirrors[$p] }
            elseif ($p.StartsWith($MachineryPrefix) -and -not $p.Substring($MachineryPrefix.Length).Contains('/')) {
                $live = Join-Path $MachineryDir ($p.Substring($MachineryPrefix.Length))
            }
            if (-not $safe -and $live -ne '' -and (Test-Path -LiteralPath $live -PathType Leaf)) {
                $liveHash = [string](@(& git hash-object -- $live 2>$null) | Select-Object -Last 1)
                if ($liveHash -ne '' -and $liveHash -eq $incomingHash) { $safe = $true }
                elseif ($liveHash -ne '' -and $liveHash -eq $localHash) { $keep = $true }
                elseif ($liveHash -ne '' -and $MemoryDir -and $p.StartsWith($MirrorPrefix)) {
                    # 2026-09-25: a memory mirror whose live file moved on after the dream copied it - a third version,
                    # neither the local copy nor the incoming one. The live file is the mirror's truth (the rebase above
                    # resolves mirror conflicts the same way), so bring the local copy to it and carry it across the move
                    # like a kept mirror; the persist then commits the newest bytes. The 03:30 dream of 09-25 lost its
                    # push this way: its loop ran 34 minutes, sessions filed memories meanwhile, and git refused the move
                    # with "Entry ... MEMORY.md not uptodate".
                    try {
                        Copy-Item -LiteralPath $live -Destination $p -Force -ErrorAction Stop
                        $keep = $true
                        $refreshed += $p
                    } catch { }
                }
            }
            if (-not $safe -and -not $keep) {
                # 2026-09-24, a third kind: an edited file OUTSIDE the paths the persist commit stages is somebody's live
                # work - a campaign ledger kept in this checkout while its snapshots are pushed through plumbing. Its local
                # bytes are carried across the move exactly like an untracked copy, and the persist never stages it. The
                # 09-24 19:30 dream's move (23:50) was refused by two such files (a campaign's LEDGER.md and NEXT.md)
                # among fifteen collisions; the other thirteen already held the incoming bytes. Inside the owned paths the
                # rule is unchanged: a third version there still blocks the move.
                $owned = $false
                foreach ($pre in $OwnedPrefixes) { if ($p.StartsWith($pre)) { $owned = $true; break } }
                if ($owned) { continue }
                $keep = $true
                $keptOther += $p
            }
            $trackedCand += [pscustomobject]@{ Path = $p; Keep = $keep; LocalHash = $localHash }
        }
        # 2026-09-25: every file above is indexed in place at its incoming entry and left where it is (Set-IndexToTarget),
        # so a job reading it during the move never finds it missing or at HEAD's bytes. Only what the helper cannot stage
        # (a deletion, a submodule, a helper failure) takes the old way: dropped, or parked and put back.
        $staging = Set-IndexToTarget -Repo $Repo -Old $old -Target $target -Paths (@($droppedPaths) + @($untrackedDiffer) + @($trackedCand | ForEach-Object { $_.Path }))
        $inPlace = New-Object System.Collections.Hashtable ([StringComparer]::Ordinal)
        if ($null -ne $staging) { $inPlace = $staging.Staged }
        else { & $Logger ("sync: the in-place index step failed (" + "$script:DreamSyncStageNote" + "); local copies are moved aside for the move and put back after it") }
        # 2026-11-15: a dropped copy is MOVED aside, never deleted, and is put back after the move whatever git did.
        # Since 2026-11-10 the absent step below marks a path with no file here as not held, so `git reset --keep` no
        # longer writes a dropped copy back. The 02:55 sync of 15 Nov staged nothing in place, deleted 3,055 identical
        # copies and wrote none of them back: five sessions lost the inputs of running jobs, and two files rewritten
        # between the facts (02:55) and the delete (03:01) were lost with their new bytes. A copy that cannot be moved
        # stays where it is and the move is refused, as before.
        $dropDir = $parkDir + '_drop'
        $removedPaths = @()
        foreach ($p in $droppedPaths) {
            if ($inPlace.ContainsKey($p)) { continue }
            try {
                $dst = Join-Path $dropDir $p
                New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) -ErrorAction Stop | Out-Null
                Move-Item -LiteralPath $p -Destination $dst -Force -ErrorAction Stop
                $removedPaths += $p
            } catch { }
        }
        $keptInPlace = @()
        $untrackedInPlace = @()
        $racedPaths = @()
        foreach ($c in $trackedCand) {
            if ($inPlace.ContainsKey($c.Path)) {
                if ($c.Keep) { $keptInPlace += $c.Path }
                continue
            }
            $dst = Join-Path $parkDir $c.Path
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
            Copy-Item -LiteralPath $c.Path -Destination $dst -Force
            $parked += $c.Path
            $raced = $false
            if (-not $c.Keep) {
                # 2026-11-15: this file was judged equal to the incoming version by a hash read minutes ago. If the
                # parked bytes no longer give that hash, a session rewrote it meanwhile: keep its newest bytes.
                $nowHash = [string](@(& git hash-object --path $c.Path -- $dst 2>$null) | Select-Object -Last 1)
                if ($nowHash -eq '' -or $nowHash -ne [string]$c.LocalHash) { $raced = $true; $racedPaths += $c.Path }
            }
            if ($c.Keep -or $raced) { $keepLocal += $c.Path }
        }
        if ($racedPaths.Count -gt 0) {
            & $Logger ("sync: " + $racedPaths.Count + " edited file(s) changed while the move was being prepared; kept at their newest bytes: " + (($racedPaths | Select-Object -First 5) -join ', '))
        }
        foreach ($p in $untrackedDiffer) {
            if ($inPlace.ContainsKey($p)) {
                $keptInPlace += $p
                $untrackedInPlace += $p
                continue
            }
            $dst = Join-Path $parkDir $p
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
            Copy-Item -LiteralPath $p -Destination $dst -Force
            $parked += $p
            $keepLocal += $p
            $untrackedParked += $p
        }
        $trackedParked = @($parked | Where-Object { $untrackedParked -notcontains $_ })
        if ($trackedParked.Count -gt 0) { & git checkout -q HEAD -- $trackedParked 2>&1 | Out-Null }
        foreach ($p in $untrackedParked) { Remove-Item -LiteralPath $p -Force }
        # 2026-11-10: nothing may run between this call and the move except the move itself; the refused branch below
        # puts these index entries back.
        $absentStaging = Set-IndexAbsentToTarget -Repo $Repo -Old $old -Target $target
        $absentN = 0
        if ($null -ne $absentStaging) { $absentN = $absentStaging.Staged.Count }
        $moveRefused = $false
        if ($null -eq $absentStaging -and ($absentCount -lt 0 -or $absentCount -gt 5000)) {
            $resetOut = @("the incoming files this computer does not hold could not be indexed in place ($absentCount of them; -1 = not counted) and the move would download them, so it was not tried")
            $moveRefused = $true
        } else {
            # 2026-11-13: the move is tried only while main is where this sync read it. A commit made here since the
            # catch-up above is carried over when it touches no incoming file (everything prepared above then still
            # holds: the incoming set and both sides of every incoming file are unchanged); otherwise the move is not
            # tried, the refused branch puts everything back and the next cycle retries.
            $lateRes = Add-LateLocalCommits -Repo $Repo -Old $old -Target $target -MemoryDir $MemoryDir -MirrorPrefix $MirrorPrefix
            if (-not $lateRes.Ok) {
                $resetOut = @($lateRes.Why + ", so the move was not tried")
                $moveRefused = $true
            } elseif ($lateRes.Count -gt 0) {
                $lateTouched = @(& git diff --name-only --no-renames $old $lateRes.Head 2>$null | Where-Object { "$_" -ne '' })
                $incAll = New-Object System.Collections.Hashtable ([StringComparer]::Ordinal)
                foreach ($q in @(& git diff --name-only --no-renames $old $target 2>$null)) { if ("$q" -ne '') { $incAll["$q"] = $true } }
                $lateClash = @($lateTouched | Where-Object { $incAll.ContainsKey("$_") })
                if ($lateTouched.Count -eq 0 -or $lateClash.Count -gt 0) {
                    $resetOut = @("" + $lateRes.Count + " commit(s) were made here while the move was being prepared and touch " + $lateClash.Count + " incoming file(s), so the move was not tried")
                    $moveRefused = $true
                } else {
                    & $Logger ("sync: " + $lateRes.Count + " commit(s) were made here while the move was being prepared (" + $old.Substring(0,7) + " -> " + $lateRes.Head.Substring(0,7) + "), none on an incoming file; replayed onto the new head as well")
                    $old = $lateRes.Head
                    $target = $lateRes.Target
                    $lateTotal += $lateRes.Count
                }
            }
            if (-not $moveRefused) {
                $resetOut = @(& git reset -q --keep $target 2>&1)
                if ($LASTEXITCODE -ne 0) { $moveRefused = $true }
            }
        }
        if ($moveRefused) {
            # the move was refused: the files indexed in place were never touched; put their index entries back
            # 2026-11-17 (S19): a failed undo keeps its record (and the .err git's message went to), so the entries can
            # be put back by hand with `python dream_sync_index.py undo <repo> <file>`; on 16 Nov the record was deleted
            # after a failed undo and 3,142 staged entries deferred the next persist.
            $undoOk = Undo-IndexToTarget -Repo $Repo -Staging $staging
            if ($undoOk) { Remove-IndexUndoFile -Staging $staging }
            if (-not $undoOk) { & $Logger ("sync: could not put back the index entries of " + $inPlace.Count + " files indexed in place; git status shows them as staged changes; undo record kept: " + "$($staging.Undo)") }
            $absentUndoOk = Undo-IndexToTarget -Repo $Repo -Staging $absentStaging
            if ($absentUndoOk) { Remove-IndexUndoFile -Staging $absentStaging }
            if (-not $absentUndoOk) { & $Logger ("sync: could not put back the index entries of " + $absentN + " absent files indexed without a download; git status shows them as staged changes; undo record kept: " + "$($absentStaging.Undo)") }
            $backFail = @(Restore-ParkedCopies -Paths $parked -ParkDir $parkDir)
            if ($backFail.Count -gt 0) {
                & $Logger ("sync: could not put back " + $backFail.Count + " parked copies; their bytes stay in " + $parkDir + ": " + (($backFail | Select-Object -First 5) -join ', '))
            } elseif (Test-Path -LiteralPath $parkDir) { Remove-Item -LiteralPath $parkDir -Recurse -Force }
            # The move was refused, so the checkout stays at $old, which does not track the paths dropped above: put
            # every dropped copy back from the incoming tree, or a waking session's own files vanish from the disk.
            # (2026-09-21 07:45: two FEI notes and thirty scripts under 06_math_research went missing this way and
            # had to be restored from main by hand.)  `git restore --source` writes the worktree only, so the file
            # comes back exactly as it was, still untracked.
            # 2026-11-15: the copy moved aside comes back first (its own bytes); git restores only what is still missing.
            $restored = 0
            $dropFail = @(Restore-DroppedCopies -Paths $removedPaths -DropDir $dropDir)
            if ($dropFail.Count -gt 0) {
                & $Logger ("sync: could not put back " + $dropFail.Count + " dropped copies; their bytes stay in " + $dropDir + ": " + (($dropFail | Select-Object -First 5) -join ', '))
            }
            foreach ($p in $removedPaths) {
                if (-not (Test-Path -LiteralPath $p)) { & git restore --source=$target --worktree -- $p 2>&1 | Out-Null }
                if (Test-Path -LiteralPath $p) { $restored++ }
            }
            $gitSaid = (($resetOut | Select-Object -First 4 | ForEach-Object { "$_" }) -join ' | ')
            & $Logger "sync: brought main to $($target.Substring(0,7)) but moving the checkout was refused (a locally modified file is among the incoming changes, or the absent incoming files could not be indexed); main left at $($old.Substring(0,7)), tonight's commit stays LOCAL ONLY; $($inPlace.Count) files indexed in place were never touched (index put back: $undoOk), $restored of $($removedPaths.Count) dropped identical untracked copies put back, $($parked.Count) parked copies put back; $($incoming.Count) incoming paths checked by $factNote; git said: $gitSaid"
            return $false
        }
        Remove-IndexUndoFile -Staging $staging
        Remove-IndexUndoFile -Staging $absentStaging
        $keepFail = @(Restore-ParkedCopies -Paths $keepLocal -ParkDir $parkDir)
        if ($keepFail.Count -gt 0) {
            & $Logger ("sync: could not put back " + $keepFail.Count + " kept copies; their bytes stay in " + $parkDir + ": " + (($keepFail | Select-Object -First 5) -join ', '))
        } elseif (Test-Path -LiteralPath $parkDir) { Remove-Item -LiteralPath $parkDir -Recurse -Force }
        # 2026-11-15: every copy moved aside for the move comes back now. Where the absent step marked its path as not
        # held, git wrote nothing and the file would otherwise be gone; the mark is cleared so git sees the file again.
        $dropFail = @(Restore-DroppedCopies -Paths $removedPaths -DropDir $dropDir)
        if ($dropFail.Count -gt 0) {
            & $Logger ("sync: could not put back " + $dropFail.Count + " dropped copies; their bytes stay in " + $dropDir + ": " + (($dropFail | Select-Object -First 5) -join ', '))
        }
        if ($removedPaths.Count -gt 0) { $null = Clear-SkipMarkOnPresentFiles -Repo $Repo }
        $keptNote ="$($keepLocal.Count + $keptInPlace.Count) kept at their local bytes ($($untrackedParked.Count + $untrackedInPlace.Count) untracked copies, $($keptOther.Count) live working files outside the dream's paths, the rest mirrors equal to their live source, $($refreshed.Count) of them refreshed from a live file that had moved on); $($inPlace.Count) files indexed in place, never touched; $absentN incoming files this computer does not hold indexed without a download; $($incoming.Count) incoming paths checked by $factNote"
        $untrackedNote = "$dropped identical untracked copies ($($removedPaths.Count) dropped for the move)"
        $lateNote = ''
        if ($lateTotal -gt 0) { $lateNote = "; $lateTotal commit(s) made here during the sync carried onto the new head" }
        if ($ahead -eq '0') {
            & $Logger "sync: local main fast-forwarded $($old.Substring(0,7)) -> $($target.Substring(0,7)) ($behind incoming commits, $untrackedNote, $($parked.Count) edited copies parked, $keptNote$lateNote)"
        } else {
            & $Logger "sync: local main rebased onto the advertised main $($old.Substring(0,7)) -> $($target.Substring(0,7)) ($ahead replayed over $behind incoming, $rounds conflict rounds, $untrackedNote, $($parked.Count) edited copies parked, $keptNote$lateNote)"
        }
        return $true
    } finally {
        Pop-Location
        $env:DREAM_SYNC_MIRRORS = $savedMirrorsEnv
    }
}
