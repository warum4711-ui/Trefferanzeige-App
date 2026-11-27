package at.kellerberg.trefferanzeige;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;

/**
 * Trefferanzeige für das Fire-Tablet: zeigt die Oberfläche des Pi im Vollbild,
 * hält den Bildschirm an und merkt sich die Adresse des Pi.
 */
public class MainActivity extends Activity {

    private static final String STANDARD_ADRESSE = "192.168.178.186";
    private static final int DATEI_WAHL = 1;

    private WebView web;
    private SharedPreferences prefs;
    private ValueCallback<Uri[]> dateiRueckgabe;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        prefs = getSharedPreferences("einstellungen", MODE_PRIVATE);

        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(20, 23, 28));
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);          // merkt sich z. B. Kaliber und Tastatur-Einstellung
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);  // nach einem Programm-Update immer die neue Oberfläche
        web.addJavascriptInterface(new Bruecke(), "TreffApp");

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                Uri u = req.getUrl();
                // Downloads (CSV) und Bilder in neuem Fenster an den Browser geben, alles andere hier laden
                String pfad = u.getPath() == null ? "" : u.getPath();
                if (pfad.endsWith(".csv")) {
                    oeffneExtern(u);
                    return true;
                }
                return false;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) zeigeFehlerseite();
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (dateiRueckgabe != null) dateiRueckgabe.onReceiveValue(null);
                dateiRueckgabe = cb;
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                try {
                    startActivityForResult(Intent.createChooser(i, "Datei wählen"), DATEI_WAHL);
                } catch (Exception e) {
                    dateiRueckgabe = null;
                    return false;
                }
                return true;
            }
        });

        // CSV-Export: Download an den Browser (Silk) übergeben, der speichert in "Downloads"
        web.setDownloadListener((url, ua, cd, mime, len) -> oeffneExtern(Uri.parse(url)));

        if (prefs.getString("adresse", null) == null) {
            frageAdresse(true);
        } else {
            laden();
        }
    }

    private String startUrl() {
        String a = prefs.getString("adresse", STANDARD_ADRESSE).trim();
        if (!a.startsWith("http://") && !a.startsWith("https://")) a = "http://" + a;
        if (a.endsWith("/")) a = a.substring(0, a.length() - 1);
        // Port 8080 ergänzen, wenn keiner angegeben ist
        String ohneSchema = a.substring(a.indexOf("://") + 3);
        if (!ohneSchema.contains(":")) a = a + ":8080";
        return a + "/";
    }

    private void laden() {
        web.loadUrl(startUrl());
    }

    private void oeffneExtern(Uri u) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (Exception ignored) {
        }
    }

    private void zeigeFehlerseite() {
        String html = "<html><head><meta name='viewport' content='width=device-width,initial-scale=1'></head>"
                + "<body style='background:#14171c;color:#eef1f5;font:22px sans-serif;padding:40px'>"
                + "<h1>Pi nicht erreichbar</h1>"
                + "<p>Adresse: <b>" + startUrl() + "</b></p>"
                + "<p style='color:#9aa4b2'>Ist der Pi eingeschaltet (1 Minute warten)? Ist das Tablet im selben WLAN?</p>"
                + "<p><button style='font-size:24px;padding:18px 30px;margin:10px' onclick='TreffApp.nochmal()'>Erneut versuchen</button>"
                + "<button style='font-size:24px;padding:18px 30px;margin:10px' onclick='TreffApp.adresse()'>Adresse ändern</button></p>"
                + "</body></html>";
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    private void frageAdresse(final boolean erstesMal) {
        final EditText feld = new EditText(this);
        feld.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        feld.setText(prefs.getString("adresse", STANDARD_ADRESSE));
        feld.setSelectAllOnFocus(true);
        new AlertDialog.Builder(this)
                .setTitle("Adresse des Pi")
                .setMessage("IP-Adresse des Stand-Pi, z. B. 192.168.178.186 (am Pi: hostname -I)")
                .setView(feld)
                .setCancelable(!erstesMal)
                .setPositiveButton("Verbinden", (d, w) -> {
                    prefs.edit().putString("adresse", feld.getText().toString().trim()).apply();
                    laden();
                })
                .setNegativeButton(erstesMal ? "Standard" : "Abbrechen", (d, w) -> {
                    if (erstesMal) {
                        prefs.edit().putString("adresse", STANDARD_ADRESSE).apply();
                        laden();
                    }
                })
                .show();
    }

    /** Aufrufe aus der Fehlerseite und aus der Oberfläche (Einstellungen → Adresse des Pi). */
    private class Bruecke {
        @JavascriptInterface
        public void nochmal() {
            runOnUiThread(MainActivity.this::laden);
        }

        @JavascriptInterface
        public void adresse() {
            runOnUiThread(() -> frageAdresse(false));
        }

        @JavascriptInterface
        public String version() {
            return "1";
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == DATEI_WAHL && dateiRueckgabe != null) {
            Uri[] ergebnis = null;
            if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                ergebnis = new Uri[]{data.getData()};
            }
            dateiRueckgabe.onReceiveValue(ergebnis);
            dateiRueckgabe = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) vollbild();
    }

    /** Navigations- und Statusleiste ausblenden; Wischen vom Rand blendet sie kurz ein. */
    @SuppressWarnings("deprecation")
    private void vollbild() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                        | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN);
    }

    @Override
    public void onBackPressed() {
        // Zurück-Taste: innerhalb der Oberfläche zurück, sonst Adresse anbieten statt App zu schließen
        if (web.canGoBack()) {
            web.goBack();
        } else {
            new AlertDialog.Builder(this)
                    .setTitle("Trefferanzeige")
                    .setItems(new String[]{"Neu laden", "Adresse des Pi ändern", "App beenden"}, (d, w) -> {
                        if (w == 0) laden();
                        else if (w == 1) frageAdresse(false);
                        else finish();
                    })
                    .show();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        vollbild();
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }
}
