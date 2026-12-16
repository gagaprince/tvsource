package com.tvsource.pan;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.zip.GZIPInputStream;

public final class Http {
    public static final String DEFAULT_UA =
            "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) " +
            "Chrome/124.0.0.0 Mobile Safari/537.36";

    private Http() {
    }

    public static String encode(String value) {
        try {
            return URLEncoder.encode(value == null ? "" : value, "UTF-8");
        } catch (Exception ignored) {
            return "";
        }
    }

    public static Response get(String url, Cookies cookies, Map<String, String> headers) throws Exception {
        return request("GET", url, null, cookies, headers);
    }

    public static Response post(String url, String body, Cookies cookies, Map<String, String> headers) throws Exception {
        return request("POST", url, body, cookies, headers);
    }

    public static Response request(
            String method,
            String url,
            String body,
            Cookies cookies,
            Map<String, String> extraHeaders
    ) throws Exception {
        String currentUrl = url;
        for (int redirect = 0; redirect < 5; redirect++) {
            HttpURLConnection connection = (HttpURLConnection) new URL(currentUrl).openConnection();
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(45000);
            connection.setInstanceFollowRedirects(false);
            connection.setRequestMethod(method);
            connection.setRequestProperty("User-Agent", DEFAULT_UA);
            connection.setRequestProperty("Accept", "application/json, text/plain, */*");
            connection.setRequestProperty("Accept-Language", "zh-CN,zh;q=0.9");
            connection.setRequestProperty("Accept-Encoding", "identity");
            if (cookies != null) {
                String cookie = cookies.header();
                if (!cookie.isEmpty()) connection.setRequestProperty("Cookie", cookie);
            }
            if (extraHeaders != null) {
                for (Map.Entry<String, String> entry : extraHeaders.entrySet()) {
                    if (entry.getKey() != null && entry.getValue() != null) {
                        connection.setRequestProperty(entry.getKey(), entry.getValue());
                    }
                }
            }
            if (body != null) {
                byte[] bytes = body.getBytes("UTF-8");
                connection.setDoOutput(true);
                connection.setFixedLengthStreamingMode(bytes.length);
                OutputStream output = connection.getOutputStream();
                output.write(bytes);
                output.close();
            }

            int status = connection.getResponseCode();
            if (cookies != null) cookies.absorb(connection.getHeaderFields());
            String location = connection.getHeaderField("Location");
            if (status >= 300 && status < 400 && location != null && !location.isEmpty()) {
                currentUrl = new URL(new URL(currentUrl), location).toString();
                connection.disconnect();
                if (status == 303 || ((status == 301 || status == 302) && "POST".equals(method))) {
                    method = "GET";
                    body = null;
                }
                continue;
            }

            InputStream input = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
            byte[] responseBody = readBody(input);
            String encoding = connection.getContentEncoding();
            if (encoding != null && encoding.toLowerCase().contains("gzip")) {
                responseBody = readBody(new GZIPInputStream(new java.io.ByteArrayInputStream(responseBody)));
            }
            Response response = new Response(status, new String(responseBody, "UTF-8"), location);
            connection.disconnect();
            return response;
        }
        throw new IllegalStateException("请求重定向次数过多");
    }

    private static byte[] readBody(InputStream input) throws Exception {
        if (input == null) return new byte[0];
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[16384];
        int total = 0;
        int count;
        while ((count = input.read(buffer)) != -1) {
            total += count;
            if (total > 8 * 1024 * 1024) throw new IllegalStateException("响应内容过大");
            output.write(buffer, 0, count);
        }
        input.close();
        return output.toByteArray();
    }

    public static final class Response {
        public final int status;
        public final String body;
        public final String location;

        Response(int status, String body, String location) {
            this.status = status;
            this.body = body;
            this.location = location;
        }
    }

    public static final class Cookies {
        private final LinkedHashMap<String, String> values = new LinkedHashMap<>();
        private final CookieStore store;

        public Cookies(CookieStore store) {
            this.store = store;
            load(store.load());
        }

        public synchronized boolean hasLoginCookie() {
            return values.containsKey("__puus") || values.containsKey("__pus");
        }

        public synchronized String header() {
            StringBuilder builder = new StringBuilder();
            for (Map.Entry<String, String> entry : values.entrySet()) {
                if (builder.length() > 0) builder.append("; ");
                builder.append(entry.getKey()).append('=').append(entry.getValue());
            }
            return builder.toString();
        }

        public synchronized void clear() {
            values.clear();
            if (store != null) store.clear();
        }

        private void load(String header) {
            if (header == null) return;
            for (String part : header.split(";")) {
                int index = part.indexOf('=');
                if (index <= 0) continue;
                String name = part.substring(0, index).trim();
                String value = part.substring(index + 1).trim();
                if (!name.isEmpty()) values.put(name, value);
            }
        }

        private void absorb(Map<String, List<String>> headers) {
            if (headers == null) return;
            boolean changed = false;
            for (Map.Entry<String, List<String>> entry : headers.entrySet()) {
                if (entry.getKey() == null || !"Set-Cookie".equalsIgnoreCase(entry.getKey())) continue;
                for (String raw : entry.getValue()) {
                    if (raw == null) continue;
                    String pair = raw.split(";", 2)[0];
                    int index = pair.indexOf('=');
                    if (index <= 0) continue;
                    String name = pair.substring(0, index).trim();
                    String value = pair.substring(index + 1).trim();
                    if (name.isEmpty()) continue;
                    if (value.isEmpty()) values.remove(name);
                    else values.put(name, value);
                    changed = true;
                }
            }
            if (changed && store != null) store.save(header());
        }
    }
}
