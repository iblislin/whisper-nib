# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# CI only (#139): what UI Automation, and so a screen reader, gets from one window, as JSON:
# [{type, name, focus, toggle}], toggle being On / Off for a check box and empty otherwise.
param([Parameter(Mandatory)][long]$Hwnd)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]$Hwnd)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Subtree, [System.Windows.Automation.Condition]::TrueCondition)
$out = foreach ($e in $all) {
    $pattern = $null
    $toggle = ''
    if ($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$pattern)) {
        $toggle = "$($pattern.Current.ToggleState)"
    }
    [pscustomobject]@{
        type = $e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', ''
        name = $e.Current.Name; focus = $e.Current.HasKeyboardFocus; toggle = $toggle
    }
}
ConvertTo-Json -Compress @($out)
