<#
.SYNOPSIS
    Zero-dependency two-tier test runner for SuchnaSetu AI (16 GB RAM, max 2 backend workers).
.EXAMPLE
    .\scripts\run_tests.ps1 -Mode fast
    .\scripts\run_tests.ps1 -Mode full
    .\scripts\run_tests.ps1 -Mode security
#>
param(
    [ValidateSet("fast", "full", "security", "ocr")]
    [string]$Mode = "fast"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"

$UnitApiSecFiles = @(
    "tests/test_api_endpoints.py",
    "tests/test_auth.py",
    "tests/test_cross_notice_intelligence.py",
    "tests/test_demo_library.py",
    "tests/test_deployment_free_tier.py",
    "tests/test_document_upload_pipeline.py",
    "tests/test_eligibility_engine.py",
    "tests/test_evidence_trust_engine.py",
    "tests/test_feature2_eligibility_matrix.py",
    "tests/test_feature_comprehensive_matrix.py",
    "tests/test_feature_edge_cases.py",
    "tests/test_huggingface_integration.py",
    "tests/test_model_lifecycle_and_dedup.py",
    "tests/test_multi_provider_llm.py",
    "tests/test_ncl_end_to_end_analysis.py",
    "tests/test_notice_multilingual_translation.py",
    "tests/test_ollama_integration.py",
    "tests/test_ollama_lifecycle_and_quota.py",
    "tests/test_output_language_end_to_end.py",
    "tests/test_pdf_ingestion.py",
    "tests/test_personal_impact_tracker.py",
    "tests/test_personalized_action_navigator.py",
    "tests/test_production_cloud_and_openrouter.py",
    "tests/test_qa_remediations.py",
    "tests/test_reading_levels.py",
    "tests/test_reliability_and_privacy.py",
    "tests/test_revision_ledger.py",
    "tests/test_security_audit_remediation.py",
    "tests/test_security_closure.py",
    "tests/test_security_remediations.py",
    "tests/test_stage3a_security_remediations.py",
    "tests/test_structured_notice_regression.py",
    "tests/test_synthetic_demo_fixtures.py",
    "tests/test_unit_pipeline.py"
)

$OcrFiles = @(
    "tests/test_evidence_based_ocr_accuracy.py",
    "tests/test_gazette_ocr_benchmark.py",
    "tests/test_hindi_ocr.py",
    "tests/test_multilingual_enhancements.py",
    "tests/test_negative_and_edge_cases.py",
    "tests/test_ocr_intelligence_and_human_review.py",
    "tests/test_ocr_review_and_502_regression.py",
    "tests/test_orientation_recovery.py",
    "tests/test_pdf_and_hindi_ocr_pipeline.py",
    "tests/test_phase_d_notice_scenarios.py",
    "tests/test_services_and_six_fields.py",
    "tests/test_universal_multilingual_ocr.py"
)

$SerialFiles = @(
    "tests/test_auth_and_real_db_persistence.py",
    "tests/test_backend_persisted_auth.py",
    "tests/test_database_migrations.py",
    "tests/test_deployment_and_auth_e2e.py",
    "tests/test_email_smtp_config.py",
    "tests/test_feature7_cross_integration.py",
    "tests/test_lan_access.py",
    "tests/test_launch_tunnel.py",
    "tests/test_live_lan_and_mobile_workflow.py",
    "tests/test_local_image_upload_csrf.py",
    "tests/test_master_e2e_acceptance.py",
    "tests/test_notifications_and_activities.py",
    "tests/test_playwright_interactive_inventory.py",
    "tests/test_playwright_react_frontend.py",
    "tests/test_process_supervisor_lifecycle.py",
    "tests/test_scenario14_playwright.py",
    "tests/test_single_language_selector_and_ui_refinement.py",
    "tests/test_storage_db.py",
    "tests/test_synthetic_demo_suite.py",
    "tests/test_theme_playwright.py",
    "tests/test_weekly_planner_and_saved_notices.py"
)

$sw = [System.Diagnostics.Stopwatch]::StartNew()

if ($Mode -eq "security") {
    & $Py -m pytest tests/test_security_closure.py tests/test_security_audit_remediation.py tests/test_security_remediations.py tests/test_stage3a_security_remediations.py tests/test_auth.py tests/test_qa_remediations.py --tb=short -q
    exit $LASTEXITCODE
}

if ($Mode -eq "ocr") {
    & $Py -m pytest @OcrFiles --tb=short -q
    exit $LASTEXITCODE
}

if ($Mode -eq "fast") {
    Write-Host "[FAST] Running Frontend (lint + vitest + tsc) in parallel with Backend Unit/API/Security..."
    $feJob = Start-Job -ScriptBlock {
        param($feDir)
        $ErrorActionPreference = "Continue"
        Set-Location $feDir
        npm run lint 2>&1
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm run test 2>&1
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npx tsc -b 2>&1
        exit $LASTEXITCODE
    } -ArgumentList (Join-Path $Root "frontend")

    Push-Location $Root
    & $Py -m pytest @UnitApiSecFiles -m "not live" --tb=short -q
    $beCode = $LASTEXITCODE
    Pop-Location

    Wait-Job $feJob | Out-Null
    $feOut = Receive-Job $feJob
    $feCode = if ($feJob.ChildJobs[0].JobStateInfo.State -eq "Failed") { 1 } else { 0 }
    Remove-Job $feJob
    Write-Host $feOut
    $sw.Stop()
    Write-Host "[FAST] Completed in $([math]::Round($sw.Elapsed.TotalSeconds, 2))s (backend=$beCode, frontend=$feCode)"
    if ($beCode -ne 0 -or $feCode -ne 0) { exit 1 }
    exit 0
}

if ($Mode -eq "full") {
    Write-Host "[FULL] Stage A: Running Frontend build+tests in parallel with 2 isolated Backend workers (Unit/API/Sec + OCR)..."
    $tmpA = Join-Path ([System.IO.Path]::GetTempPath()) "suchnasetu_w1_$([guid]::NewGuid().ToString('N').Substring(0,8))"
    $tmpB = Join-Path ([System.IO.Path]::GetTempPath()) "suchnasetu_w2_$([guid]::NewGuid().ToString('N').Substring(0,8))"
    New-Item -ItemType Directory -Force -Path $tmpA, $tmpB | Out-Null

    $feJob = Start-Job -ScriptBlock {
        param($feDir)
        $ErrorActionPreference = "Continue"
        Set-Location $feDir
        npm run lint 2>&1; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm run test 2>&1; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm run build 2>&1; exit $LASTEXITCODE
    } -ArgumentList (Join-Path $Root "frontend")

    $ocrJob = Start-Job -ScriptBlock {
        param($rootDir, $pyExe, $files, $wDir)
        $ErrorActionPreference = "Continue"
        Set-Location $rootDir
        $env:DATABASE_PATH = Join-Path $wDir "ocr_worker.db"
        $env:SESSION_STORAGE_DIR = Join-Path $wDir "sessions"
        & $pyExe -m pytest @files -m "not live" --tb=short -q 2>&1
        exit $LASTEXITCODE
    } -ArgumentList $Root, $Py, $OcrFiles, $tmpB

    Push-Location $Root
    $env:DATABASE_PATH = Join-Path $tmpA "unit_worker.db"
    $env:SESSION_STORAGE_DIR = Join-Path $tmpA "sessions"
    & $Py -m pytest @UnitApiSecFiles -m "not live" --tb=short -q
    $w1Code = $LASTEXITCODE
    Remove-Item Env:DATABASE_PATH -ErrorAction SilentlyContinue
    Remove-Item Env:SESSION_STORAGE_DIR -ErrorAction SilentlyContinue
    Pop-Location

    Wait-Job $feJob, $ocrJob | Out-Null
    $feOut = Receive-Job $feJob
    $ocrOut = Receive-Job $ocrJob
    $feCode = if ($feJob.State -eq "Failed") { 1 } else { 0 }
    $ocrCode = if ($ocrJob.State -eq "Failed") { 1 } else { 0 }
    Remove-Job $feJob, $ocrJob
    Remove-Item -Recurse -Force $tmpA, $tmpB -ErrorAction SilentlyContinue

    Write-Host "=== FRONTEND ==="
    Write-Host $feOut
    Write-Host "=== WORKER 2 (OCR) ==="
    Write-Host $ocrOut

    Write-Host "[FULL] Stage B: Running shared-DB, port-binding, and Playwright suites sequentially..."
    Push-Location $Root
    & $Py -m pytest @SerialFiles -m "not live" --tb=short -q
    $serialCode = $LASTEXITCODE
    Pop-Location

    $sw.Stop()
    Write-Host "[FULL] Completed in $([math]::Round($sw.Elapsed.TotalSeconds, 2))s (w1=$w1Code, ocr=$ocrCode, fe=$feCode, serial=$serialCode)"
    if ($w1Code -ne 0 -or $ocrCode -ne 0 -or $feCode -ne 0 -or $serialCode -ne 0) { exit 1 }
    exit 0
}
