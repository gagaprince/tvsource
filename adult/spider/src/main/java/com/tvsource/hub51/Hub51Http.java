package com.tvsource.hub51;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.GZIPInputStream;

public final class Hub51Http {
    public static final String USER_AGENT =
            "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) " +
            "Chrome/124.0.0.0 Mobile Safari/537.36";
    private static final int MAX_BYTES = 8 * 1024 * 1024;

    private final Map<String, String> cookies = new LinkedHashMap<>();

    public Response get(String url, String referer) throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(url).openConnection();
        try {
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(35000);
            connection.setInstanceFollowRedirects(true);
            connection.setRequestMethod("GET");
            connection.setRequestProperty("User-Agent", USER_AGENT);
            connection.setRequestProperty("Accept", "text/html,application/json;q=0.9,*/*;q=0.8");
            connection.setRequestProperty("Accept-Language", "zh-CN,zh;q=0.9");
            connection.setRequestProperty("Accept-Encoding", "identity");
            if (referer != null && !referer.isEmpty()) {
                connection.setRequestProperty("Referer", referer);
            }
            if (!cookies.isEmpty()) {
                StringBuilder cookieHeader = new StringBuilder();
                for (Map.Entry<String, String> entry : cookies.entrySet()) {
                    if (cookieHeader.length() > 0) cookieHeader.append("; ");
                    cookieHeader.append(entry.getKey()).append('=').append(entry.getValue());
                }
                connection.setRequestProperty("Cookie", cookieHeader.toString());
            }

            int status = connection.getResponseCode();
            absorbCookies(connection.getHeaderFields());
            InputStream input = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
            byte[] bytes = readBody(input);
            String encoding = connection.getContentEncoding();
            if (encoding != null && encoding.toLowerCase().contains("gzip")) {
                bytes = readBody(new GZIPInputStream(new ByteArrayInputStream(bytes)));
            }
            return new Response(status, new String(bytes, "UTF-8"));
        } finally {
            connection.disconnect();
        }
    }

    private void absorbCookies(Map<String, List<String>> headers) {
        if (headers == null) return;
        for (Map.Entry<String, List<String>> entry : headers.entrySet()) {
            if (entry.getKey() == null || !"Set-Cookie".equalsIgnoreCase(entry.getKey())) continue;
            for (String value : entry.getValue()) {
                if (value == null) continue;
                int semicolon = value.indexOf(';');
                String pair = semicolon >= 0 ? value.substring(0, semicolon) : value;
                int equals = pair.indexOf('=');
                if (equals <= 0) continue;
                cookies.put(pair.substring(0, equals).trim(), pair.substring(equals + 1).trim());
            }
        }
    }

    private static byte[] readBody(InputStream input) throws Exception {
        if (input == null) return new byte[0];
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[16384];
        int total = 0;
        int count;
        while ((count = input.read(buffer)) != -1) {
            total += count;
            if (total > MAX_BYTES) throw new IllegalStateException("响应内容过大");
            output.write(buffer, 0, count);
        }
        input.close();
        return output.toByteArray();
    }

    public static final class Response {
        public final int status;
        public final String body;

        public Response(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }
}
