Add-Type @'
using System;
using System.Runtime.InteropServices;
public class W32v {
  [DllImport("user32.dll")] public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint flags, uint timeout, out IntPtr result);
}
'@
$pid2 = $args[0]
$p = Get-Process -Id $pid2
$h = $p.MainWindowHandle
Write-Output ("顶层 HWND: " + $h)
$r = [IntPtr]::Zero
[W32v]::SendMessageTimeout($h, 0x3D, [IntPtr]::Zero, [IntPtr](-4), 2, 1000, [ref]$r) | Out-Null
Write-Output ("WM_GETOBJECT 返回: " + $r.ToInt64() + "  (0=已拦截, 非0=仍提供无障碍对象)")
