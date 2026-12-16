package com.tvsource.pan;

import android.app.Activity;
import android.app.Dialog;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.EncodeHintType;
import com.google.zxing.WriterException;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;

import org.json.JSONObject;

import java.lang.reflect.Method;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

public final class QrAuth {
    private static final long TIMEOUT_MILLIS = 180000;

    private QrAuth() {
    }

    public static void login(Http.Cookies cookies) throws Exception {
        Activity activity = currentActivity();
        if (activity == null || activity.isFinishing()) {
            throw new QuarkException("无法打开扫码窗口，请保持在 TV 详情页后重试");
        }

        String requestId = UUID.randomUUID().toString();
        String tokenUrl = "https://uop.quark.cn/cas/ajax/getTokenForQrcodeLogin"
                + "?client_id=532&v=1.2&request_id=" + Http.encode(requestId);
        Http.Response tokenResponse = Http.get(tokenUrl, cookies, htmlHeaders());
        JSONObject tokenJson = json(tokenResponse);
        JSONObject tokenData = tokenJson.optJSONObject("data");
        JSONObject tokenMembers = tokenData == null ? null : tokenData.optJSONObject("members");
        String token = tokenMembers == null ? "" : tokenMembers.optString("token");
        if (token.isEmpty()) throw new QuarkException("获取夸克登录二维码失败，请稍后重试");

        String qrContent = "https://su.quark.cn/4_eMHBJ?token=" + Http.encode(token)
                + "&client_id=532&ssb=weblogin&uc_param_str=&uc_biz_str="
                + Http.encode("S:custom|OPT:SAREA@0|OPT:IMMERSIVE@1|OPT:BACK_BTN_STYLE@0");
        Bitmap qrBitmap = createQrBitmap(qrContent, 720);

        AtomicBoolean cancelled = new AtomicBoolean(false);
        AtomicBoolean finished = new AtomicBoolean(false);
        CountDownLatch cancelLatch = new CountDownLatch(1);
        Dialog[] dialogRef = new Dialog[1];
        TextView[] statusRef = new TextView[1];

        activity.runOnUiThread(() -> {
            Dialog dialog = new Dialog(activity, android.R.style.Theme_Material_Light_Dialog);
            dialog.requestWindowFeature(Window.FEATURE_NO_TITLE);
            dialog.setCancelable(true);
            dialog.setCanceledOnTouchOutside(false);

            int padding = dp(activity, 24);
            LinearLayout layout = new LinearLayout(activity);
            layout.setOrientation(LinearLayout.VERTICAL);
            layout.setGravity(Gravity.CENTER);
            layout.setPadding(padding, padding, padding, padding);

            TextView title = new TextView(activity);
            title.setText("夸克网盘授权");
            title.setTextSize(22);
            title.setTextColor(Color.rgb(24, 32, 40));
            title.setGravity(Gravity.CENTER);
            layout.addView(title, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

            ImageView image = new ImageView(activity);
            image.setImageBitmap(qrBitmap);
            image.setContentDescription("夸克登录二维码");
            LinearLayout.LayoutParams imageParams = new LinearLayout.LayoutParams(dp(activity, 300), dp(activity, 300));
            imageParams.topMargin = dp(activity, 16);
            imageParams.bottomMargin = dp(activity, 12);
            layout.addView(image, imageParams);

            TextView status = new TextView(activity);
            status.setText("请使用夸克 App 扫码，并在手机上确认");
            status.setTextSize(15);
            status.setGravity(Gravity.CENTER);
            status.setTextColor(Color.rgb(80, 88, 96));
            layout.addView(status, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            statusRef[0] = status;

            TextView notice = new TextView(activity);
            notice.setText("登录态仅加密保存在本设备；按返回键取消");
            notice.setTextSize(13);
            notice.setGravity(Gravity.CENTER);
            notice.setTextColor(Color.rgb(120, 128, 136));
            LinearLayout.LayoutParams noticeParams = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            noticeParams.topMargin = dp(activity, 8);
            layout.addView(notice, noticeParams);

            Button cancel = new Button(activity);
            cancel.setText("取消");
            LinearLayout.LayoutParams buttonParams = new LinearLayout.LayoutParams(
                    dp(activity, 160), ViewGroup.LayoutParams.WRAP_CONTENT);
            buttonParams.topMargin = dp(activity, 14);
            layout.addView(cancel, buttonParams);
            cancel.setOnClickListener(view -> dialog.cancel());

            dialog.setContentView(layout, new ViewGroup.LayoutParams(
                    dp(activity, 440), ViewGroup.LayoutParams.WRAP_CONTENT));
            dialog.setOnCancelListener(which -> {
                if (!finished.get()) {
                    cancelled.set(true);
                    cancelLatch.countDown();
                }
            });
            dialog.setOnDismissListener(which -> {
                if (!finished.get()) {
                    cancelled.set(true);
                    cancelLatch.countDown();
                }
            });
            dialogRef[0] = dialog;
            dialog.show();
            cancel.requestFocus();
        });

        try {
            long deadline = System.currentTimeMillis() + TIMEOUT_MILLIS;
            while (System.currentTimeMillis() < deadline) {
                if (cancelled.get()) throw new QuarkException("已取消夸克授权");
                if (cancelLatch.await(2, TimeUnit.SECONDS)) {
                    if (cancelled.get()) throw new QuarkException("已取消夸克授权");
                }

                String pollUrl = "https://uop.quark.cn/cas/ajax/getServiceTicketByQrcodeToken"
                        + "?client_id=532&v=1.2&token=" + Http.encode(token)
                        + "&request_id=" + Http.encode(UUID.randomUUID().toString());
                Http.Response pollResponse = Http.get(pollUrl, cookies, htmlHeaders());
                JSONObject pollJson = json(pollResponse);
                int status = pollJson.optInt("status", -1);
                JSONObject members = pollJson.optJSONObject("data") == null ? null :
                        pollJson.getJSONObject("data").optJSONObject("members");
                String ticket = members == null ? "" : members.optString("service_ticket");

                if (status == 2000000 && !ticket.isEmpty()) {
                    updateStatus(activity, statusRef, "授权成功，正在读取网盘…");
                    completeLogin(cookies, ticket);
                    return;
                }
                String message = pollJson.optString("message", "");
                if (message.contains("过期") || message.contains("失效") || message.contains("取消")) {
                    throw new QuarkException("二维码已失效，请重新打开网盘结果");
                }
            }
            throw new QuarkException("扫码授权超时，请重新打开网盘结果");
        } finally {
            finished.set(true);
            activity.runOnUiThread(() -> {
                if (dialogRef[0] != null && dialogRef[0].isShowing()) dialogRef[0].dismiss();
            });
        }
    }

    private static void completeLogin(Http.Cookies cookies, String ticket) throws Exception {
        String url = "https://pan.quark.cn/account/info?st=" + Http.encode(ticket) + "&lw=scan";
        Http.Response response = Http.get(url, cookies, htmlHeaders());
        if (response.status != 200) throw new QuarkException("夸克授权确认失败（HTTP " + response.status + "）");
        if (!cookies.hasLoginCookie()) throw new QuarkException("夸克登录态写入失败，请重试");
    }

    private static void updateStatus(Activity activity, TextView[] view, String text) {
        activity.runOnUiThread(() -> {
            if (view[0] != null) view[0].setText(text);
        });
    }

    private static Activity currentActivity() {
        try {
            Class<?> appClass = Class.forName("com.fongmi.android.tv.App");
            Method method = appClass.getMethod("activity");
            Object value = method.invoke(null);
            return value instanceof Activity ? (Activity) value : null;
        } catch (Exception ignored) {
            return null;
        }
    }

    private static Bitmap createQrBitmap(String content, int size) throws WriterException {
        Map<EncodeHintType, Object> hints = new HashMap<>();
        hints.put(EncodeHintType.CHARACTER_SET, "UTF-8");
        hints.put(EncodeHintType.MARGIN, 1);
        BitMatrix matrix = new QRCodeWriter().encode(content, BarcodeFormat.QR_CODE, size, size, hints);
        int[] pixels = new int[size * size];
        for (int y = 0; y < size; y++) {
            for (int x = 0; x < size; x++) {
                pixels[y * size + x] = matrix.get(x, y) ? Color.BLACK : Color.WHITE;
            }
        }
        Bitmap bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        bitmap.setPixels(pixels, 0, size, 0, 0, size, size);
        return bitmap;
    }

    private static JSONObject json(Http.Response response) throws Exception {
        if (response.status != 200) throw new QuarkException("夸克登录服务暂时不可用（HTTP " + response.status + "）");
        return new JSONObject(response.body);
    }

    private static Map<String, String> htmlHeaders() {
        Map<String, String> headers = new HashMap<>();
        headers.put("Referer", "https://pan.quark.cn/");
        headers.put("Origin", "https://pan.quark.cn");
        return headers;
    }

    private static int dp(Activity activity, int value) {
        return Math.round(value * activity.getResources().getDisplayMetrics().density);
    }
}
