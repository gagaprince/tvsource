package com.tvsource.pan;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class WoggClient {
    public static final String DEFAULT_BASE = "https://www.wogg.net";

    private static final String USER_AGENT =
            "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 " +
            "Chrome/120 Mobile Safari/537.36";
    private static final long SEARCH_TTL = 10 * 60 * 1000L;
    private static final long DETAIL_TTL = 60 * 60 * 1000L;
    private static final long EMPTY_DETAIL_TTL = 5 * 60 * 1000L;

    private static final Pattern SEARCH_ITEM = Pattern.compile(
            "<div\\b[^>]*class=\"[^\"]*\\bmodule-search-item\\b[^\"]*\"[^>]*>",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern ROW = Pattern.compile(
            "<div\\b[^>]*class=\"[^\"]*\\bmodule-row-one\\b[^\"]*\"[^>]*>",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern ANCHOR = Pattern.compile("<a\\b[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final Pattern IMAGE = Pattern.compile("<img\\b[^>]*>", Pattern.CASE_INSENSITIVE);
    private static final Pattern TAG_ATTR = Pattern.compile(
            "([:@\\w-]+)\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)'|([^\\s>]+))",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DETAIL_LINK = Pattern.compile(
            "/voddetail/(\\d+)\\.html", Pattern.CASE_INSENSITIVE);
    private static final Pattern QUARK_LINK = Pattern.compile(
            "(?:https?:)?//pan\\.quark\\.cn/s/[A-Za-z0-9_-]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern YEAR = Pattern.compile(">\\s*((?:19|20)\\d{2})\\s*<");
    private static final Pattern SERIAL = Pattern.compile(
            "class=\"video-serial\"[^>]*>(.*?)</a>",
            Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
    private static final Pattern PAGE_TITLE = Pattern.compile(
            "<h1\\b[^>]*class=\"[^\"]*\\bpage-title\\b[^\"]*\"[^>]*>(.*?)</h1>",
            Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
    private static final Pattern DESCRIPTION = Pattern.compile(
            "<p\\b[^>]*class=\"[^\"]*\\bsqjj_a\\b[^\"]*\"[^>]*>(.*?)</p>",
            Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
    private static final Pattern SHORT_DESCRIPTION = Pattern.compile(
            "<p\\b[^>]*class=\"[^\"]*\\bzkjj_a\\b[^\"]*\"[^>]*>(.*?)</p>",
            Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
    private static final Pattern PASSCODE = Pattern.compile(
            "(?:提取码|访问码|密码)\\s*[:：=]?\\s*([A-Za-z0-9]{4})",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern NON_VIDEO = Pattern.compile(
            "\\.(?:epub|txt|pdf|mobi|azw3|zip|rar|7z|exe|apk|iso)(?:$|[\\s\\[（(])" +
            "|有声小说|有声剧|电子书",
            Pattern.CASE_INSENSITIVE);

    private final String base;
    private final LinkedHashMap<String, CacheEntry> cache = new LinkedHashMap<String, CacheEntry>() {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, CacheEntry> eldest) {
            return size() > 100;
        }
    };

    public WoggClient(String configuredBase) {
        String value = configuredBase == null ? "" : configuredBase.trim();
        if (value.isEmpty()) value = DEFAULT_BASE;
        while (value.endsWith("/")) value = value.substring(0, value.length() - 1);
        base = value;
    }

    public SearchResult search(String keyword, int page) throws Exception {
        int safePage = Math.max(1, page);
        String cacheKey = "search:" + keyword + ":" + safePage;
        SearchResult cached = (SearchResult) cached(cacheKey);
        if (cached != null) return cached;

        String encoded = Http.encode(keyword).replace("+", "%20");
        String path = "/index.php/vodsearch/" + encoded + "----------" + safePage + "---.html";
        String html = get(path);
        List<SearchItem> parsed = parseSearch(html, base);
        List<SearchItem> accepted = new ArrayList<>();
        for (SearchItem item : parsed) {
            if (titleMatches(keyword, item.title) && !NON_VIDEO.matcher(item.title).find()) {
                accepted.add(item);
            }
        }

        SearchResult result = new SearchResult();
        result.page = safePage;
        result.pageCount = parsed.size() >= 20 ? safePage + 1 : safePage;
        result.items = accepted;
        store(cacheKey, result, SEARCH_TTL);
        return result;
    }

    public Detail detail(int detailId) throws Exception {
        String cacheKey = "detail:" + detailId;
        Detail cached = (Detail) cached(cacheKey);
        if (cached != null) return cached;

        String html = get("/voddetail/" + detailId + ".html");
        Detail result = parseDetail(html);
        result.detailId = detailId;
        store(cacheKey, result, result.shares.isEmpty() ? EMPTY_DETAIL_TTL : DETAIL_TTL);
        return result;
    }

    private String get(String path) throws Exception {
        Map<String, String> headers = new HashMap<>();
        headers.put("Accept", "text/html,application/xhtml+xml");
        headers.put("User-Agent", USER_AGENT);
        Http.Response response;
        try {
            response = Http.get(base + path, null, headers);
        } catch (Exception error) {
            throw new WoggException("玩偶哥哥连接超时或中断，请检查电视网络", error);
        }
        if (response.status == 404) throw new WoggException("玩偶哥哥详情不存在");
        boolean challenged = contains(response.body, "Just a moment")
                || contains(response.body, "cf-challenge")
                || contains(response.body, "安全验证");
        if (response.status == 403 || response.status == 503 || challenged) {
            throw new WoggException("玩偶哥哥要求访问验证，请将电视切换到家庭宽带后重试");
        }
        if (response.status != 200) {
            throw new WoggException("玩偶哥哥暂时不可用（HTTP " + response.status + "）");
        }
        return response.body;
    }

    private synchronized Object cached(String key) {
        CacheEntry entry = cache.get(key);
        if (entry == null) return null;
        if (entry.expiresAt < System.currentTimeMillis()) {
            cache.remove(key);
            return null;
        }
        return entry.value;
    }

    private synchronized void store(String key, Object value, long ttl) {
        cache.put(key, new CacheEntry(System.currentTimeMillis() + ttl, value));
    }

    static List<SearchItem> parseSearch(String html, String baseUrl) {
        List<SearchItem> items = new ArrayList<>();
        if (html == null) return items;
        List<Integer> starts = blockStarts(SEARCH_ITEM, html);
        for (int index = 0; index < starts.size(); index++) {
            int end = index + 1 < starts.size() ? starts.get(index + 1) : html.length();
            String block = html.substring(starts.get(index), end);
            SearchItem item = new SearchItem();
            item.detailId = 0;

            Matcher anchors = ANCHOR.matcher(block);
            while (anchors.find()) {
                String tag = anchors.group();
                Map<String, String> attrs = attrs(tag);
                String href = attrs.get("href");
                if (href == null) continue;
                Matcher detailMatcher = DETAIL_LINK.matcher(href);
                if (!detailMatcher.find()) continue;
                if (item.detailId == 0) item.detailId = parseInt(detailMatcher.group(1));
                String candidate = attrs.get("title");
                if (candidate != null && !candidate.trim().isEmpty()
                        && !candidate.startsWith("下载") && item.title.isEmpty()) {
                    item.title = candidate.trim();
                }
            }
            if (item.detailId == 0) continue;

            Matcher images = IMAGE.matcher(block);
            while (images.find()) {
                Map<String, String> attrs = attrs(images.group());
                String poster = attrs.get("data-src");
                if (poster == null || poster.isEmpty()) poster = attrs.get("src");
                if (poster != null && !poster.isEmpty()) {
                    item.poster = absoluteUrl(poster, baseUrl);
                    break;
                }
            }

            Matcher yearMatcher = YEAR.matcher(block);
            if (yearMatcher.find()) item.year = yearMatcher.group(1);
            Matcher serialMatcher = SERIAL.matcher(block);
            if (serialMatcher.find()) item.status = cleanText(serialMatcher.group(1));
            if (item.title.isEmpty()) item.title = "玩偶哥哥 " + item.detailId;
            items.add(item);
        }
        return items;
    }

    static Detail parseDetail(String html) {
        Detail detail = new Detail();
        if (html == null) return detail;
        Matcher title = PAGE_TITLE.matcher(html);
        if (title.find()) detail.title = cleanText(title.group(1));
        Matcher description = DESCRIPTION.matcher(html);
        boolean hasDescription = description.find();
        if (!hasDescription) {
            description = SHORT_DESCRIPTION.matcher(html);
            hasDescription = description.find();
        }
        if (hasDescription) detail.content = cleanText(description.group(1));

        List<Integer> starts = blockStarts(ROW, html);
        if (starts.isEmpty()) starts.add(0);
        for (int index = 0; index < starts.size(); index++) {
            int end = index + 1 < starts.size() ? starts.get(index + 1) : html.length();
            String block = html.substring(starts.get(index), end);
            List<String> candidates = new ArrayList<>();
            Matcher anchors = ANCHOR.matcher(block);
            while (anchors.find()) {
                Map<String, String> attrs = attrs(anchors.group());
                if (attrs.get("data-clipboard-text") != null) {
                    candidates.add(attrs.get("data-clipboard-text"));
                }
                if (attrs.get("href") != null) candidates.add(attrs.get("href"));
            }
            Matcher rawLinks = QUARK_LINK.matcher(block);
            while (rawLinks.find()) candidates.add(rawLinks.group());

            for (String candidate : candidates) {
                Matcher quark = QUARK_LINK.matcher(candidate);
                if (!quark.find()) continue;
                String url = quark.group();
                if (url.startsWith("//")) url = "https:" + url;
                if (url.startsWith("http://")) url = "https://" + url.substring(7);
                if (containsUrl(detail.shares, url)) continue;
                ShareLink link = new ShareLink();
                link.url = url;
                link.passcode = passcode(block, candidate);
                detail.shares.add(link);
            }
        }
        return detail;
    }

    private static String passcode(String block, String candidate) {
        String queryPasscode = queryParameter(candidate, "pwd");
        if (queryPasscode.isEmpty()) queryPasscode = queryParameter(candidate, "password");
        if (queryPasscode.isEmpty()) queryPasscode = queryParameter(candidate, "passcode");
        if (!queryPasscode.isEmpty()) return queryPasscode;
        Matcher matcher = PASSCODE.matcher(cleanText(block));
        return matcher.find() ? matcher.group(1) : "";
    }

    private static String queryParameter(String url, String wanted) {
        int question = url.indexOf('?');
        if (question < 0) return "";
        String query = url.substring(question + 1);
        int hash = query.indexOf('#');
        if (hash >= 0) query = query.substring(0, hash);
        for (String part : query.split("&")) {
            int equals = part.indexOf('=');
            if (equals <= 0) continue;
            String name = part.substring(0, equals);
            if (!wanted.equalsIgnoreCase(name)) continue;
            try {
                return java.net.URLDecoder.decode(part.substring(equals + 1), "UTF-8");
            } catch (Exception ignored) {
                return "";
            }
        }
        return "";
    }

    private static boolean containsUrl(List<ShareLink> links, String url) {
        String normalized = url.toLowerCase();
        while (normalized.endsWith("/")) normalized = normalized.substring(0, normalized.length() - 1);
        for (ShareLink link : links) {
            String existing = link.url.toLowerCase();
            while (existing.endsWith("/")) existing = existing.substring(0, existing.length() - 1);
            if (existing.equals(normalized)) return true;
        }
        return false;
    }

    private static List<Integer> blockStarts(Pattern pattern, String html) {
        List<Integer> starts = new ArrayList<>();
        Matcher matcher = pattern.matcher(html);
        while (matcher.find()) starts.add(matcher.start());
        return starts;
    }

    private static Map<String, String> attrs(String tag) {
        Map<String, String> result = new HashMap<>();
        Matcher matcher = TAG_ATTR.matcher(tag);
        while (matcher.find()) {
            String value = matcher.group(2);
            if (value == null) value = matcher.group(3);
            if (value == null) value = matcher.group(4);
            result.put(matcher.group(1).toLowerCase(), decodeHtml(value == null ? "" : value));
        }
        return result;
    }

    private static String absoluteUrl(String value, String baseUrl) {
        String url = decodeHtml(value.trim());
        if (url.startsWith("//")) return "https:" + url;
        if (url.startsWith("/")) return baseUrl + url;
        return url;
    }

    private static String cleanText(String value) {
        if (value == null) return "";
        String withoutTags = value.replaceAll("(?s)<[^>]+>", " ");
        return decodeHtml(withoutTags).replaceAll("\\s+", " ").trim();
    }

    private static String decodeHtml(String value) {
        String result = value
                .replace("&amp;", "&")
                .replace("&quot;", "\"")
                .replace("&#39;", "'")
                .replace("&lt;", "<")
                .replace("&gt;", ">")
                .replace("&nbsp;", " ");
        Matcher numeric = Pattern.compile("&#(x?[0-9a-fA-F]+);").matcher(result);
        StringBuffer buffer = new StringBuffer();
        while (numeric.find()) {
            try {
                String digits = numeric.group(1);
                int codePoint = digits.toLowerCase().startsWith("x")
                        ? Integer.parseInt(digits.substring(1), 16)
                        : Integer.parseInt(digits);
                numeric.appendReplacement(buffer, Matcher.quoteReplacement(new String(Character.toChars(codePoint))));
            } catch (Exception ignored) {
                numeric.appendReplacement(buffer, Matcher.quoteReplacement(numeric.group()));
            }
        }
        numeric.appendTail(buffer);
        return buffer.toString();
    }

    private static boolean titleMatches(String keyword, String title) {
        String normalizedKeyword = normalizeTitle(keyword);
        String normalizedTitle = normalizeTitle(title);
        if (normalizedKeyword.isEmpty() || normalizedTitle.isEmpty()) return false;
        if (normalizedTitle.contains(normalizedKeyword)) return true;
        for (String token : keyword.trim().split("\\s+")) {
            String normalizedToken = normalizeTitle(token);
            if (normalizedToken.length() >= 2 && !normalizedTitle.contains(normalizedToken)) {
                return false;
            }
        }
        return true;
    }

    private static String normalizeTitle(String value) {
        StringBuilder result = new StringBuilder();
        for (int index = 0; index < value.length();) {
            int codePoint = value.codePointAt(index);
            if (Character.isLetterOrDigit(codePoint)) result.appendCodePoint(codePoint);
            index += Character.charCount(codePoint);
        }
        return result.toString().toLowerCase();
    }

    private static int parseInt(String value) {
        try {
            return Integer.parseInt(value);
        } catch (Exception ignored) {
            return 0;
        }
    }

    private static boolean contains(String value, String needle) {
        return value != null && value.toLowerCase().contains(needle.toLowerCase());
    }

    public static final class SearchResult {
        public int page;
        public int pageCount;
        public List<SearchItem> items = new ArrayList<>();
    }

    public static final class SearchItem {
        public int detailId;
        public String title = "";
        public String poster = "";
        public String year = "";
        public String status = "";
    }

    public static final class Detail {
        public int detailId;
        public String title = "";
        public String content = "";
        public List<ShareLink> shares = new ArrayList<>();
    }

    public static final class ShareLink {
        public String url = "";
        public String passcode = "";
    }

    public static final class WoggException extends QuarkException {
        public WoggException(String message) {
            super(message);
        }

        public WoggException(String message, Throwable cause) {
            super(message, cause);
        }
    }

    private static final class CacheEntry {
        final long expiresAt;
        final Object value;

        CacheEntry(long expiresAt, Object value) {
            this.expiresAt = expiresAt;
            this.value = value;
        }
    }
}
