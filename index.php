<?php
$distPath = __DIR__ . '/pos-app/dist/index.html';

if (file_exists($distPath)) {
    $html = file_get_contents($distPath);

    $scriptDirectory = str_replace('\\', '/', dirname($_SERVER['SCRIPT_NAME'] ?? '/'));
    $basePath = $scriptDirectory === '/' || $scriptDirectory === '.' ? '' : rtrim($scriptDirectory, '/');
    $distUrl = $basePath . '/pos-app/dist';
    $html = str_replace('/assets/', $distUrl . '/assets/', $html);
    $html = str_replace('src="/config.js"', 'src="' . $distUrl . '/config.js"', $html);
    $html = str_replace('href="/manifest.webmanifest"', 'href="' . $distUrl . '/manifest.webmanifest"', $html);
    $html = str_replace('href="/favicon.ico"', 'href="' . $distUrl . '/favicon.ico"', $html);
    $html = str_replace('href="/favicon.svg"', 'href="' . $distUrl . '/favicon.svg"', $html);
    $html = str_replace('href="/icons.svg"', 'href="' . $distUrl . '/icons.svg"', $html);

    echo $html;
} else {
    http_response_code(503);
    echo "Aplikasi belum di-build. Jalankan npm run build di folder pos-app terlebih dahulu.";
}
?>