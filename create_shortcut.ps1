$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut("$env:USERPROFILE\Desktop\NFT Metadata Tool.lnk")
$Shortcut.TargetPath = "$env:USERPROFILE\nft-metadata-tool\start.bat"
$Shortcut.WorkingDirectory = "$env:USERPROFILE\nft-metadata-tool"
$Shortcut.IconLocation = "shell32.dll,12"
$Shortcut.Description = "Launch NFT Metadata Tool Dashboard"
$Shortcut.Save()
Write-Host "Shortcut created on Desktop!"
