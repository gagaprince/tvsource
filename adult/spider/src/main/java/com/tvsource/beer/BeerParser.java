package com.tvsource.beer;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class BeerParser {
    private static final Pattern ARTICLE = Pattern.compile(
            "<article\\b[\\s\\S]*?</article>", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern ARCHIVE_ID = Pattern.compile(
            "\\bhref\\s*=\\s*[\"']/archives/(\\d+)/[\"']", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern H2 = Pattern.compile(
            "<h2\\b[^>]*>([\\s\\S]*?)</h2>", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern H1 = Pattern.compile(
            "<h1\\b[^>]*>([\\s\\S]*?)</h1>", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern IMAGE = Pattern.compile(
            "\\b(?:x-bg-loader-url|z-bg-loader-url|z-image-loader-url|data-src)" +
            "\\s*=\\s*[\"']([^\"']+)[\"']",
            Pattern.CASE_INSENSITIVE
    );
    private static final Pattern PAGE_INFO = Pattern.compile(
            "<span\\b[^>]*class\\s*=\\s*[\"'][^\"']*\\bpage-info\\b[^\"']*[\"'][^>]*>" +
            "\\s*(\\d+)\\s*/\\s*(\\d+)\\s*</span>",
            Pattern.CASE_INSENSITIVE
    );
    private static final Pattern REMARKS = Pattern.compile(
            "(更新至\\s*\\d+\\s*集|全\\s*\\d+\\s*集|第\\s*\\d+(?:-\\d+)?\\s*集|\\d+(?:-\\d+)?集)"
    );
    private static final Pattern POST_META = Pattern.compile(
            "<ul\\b[^>]*class\\s*=\\s*[\"'][^\"']*\\bpost-meta\\b[^\"']*[\"'][^>]*>" +
            "([\\s\\S]*?)</ul>", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern CATEGORY_LINK = Pattern.compile(
            "<a\\b[^>]*href\\s*=\\s*[\"'][^\"']*/category/[^\"']+[\"'][^>]*>" +
            "([\\s\\S]*?)</a>", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern META_IMAGE = Pattern.compile(
            "<meta\\b[^>]*\\bitemprop\\s*=\\s*[\"']image[\"'][^>]*>",
            Pattern.CASE_INSENSITIVE
    );
    private static final Pattern PLAYER = Pattern.compile(
            "<div\\b[^>]*\\bclass\\s*=\\s*[\"'][^\"']*\\bdplayer\\b[^\"']*[\"'][^>]*>",
            Pattern.CASE_INSENSITIVE
    );
    private static final Pattern TAG_ATTR = Pattern.compile(
            "([a-zA-Z_:][-\\w:.]*)\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)')"
    );
    private static final Pattern DENIED = Pattern.compile(
            "未成年|幼女|儿童|萝莉|正太|学生|校园|童颜|少女|" +
            "强奸|乱伦|侵犯|凌辱|欺辱|暴力|血腥|" +
            "偷拍|偷窥|自拍|私拍|探花|嫖娼|卖淫|约炮|" +
            "人兽|兽交|换脸|网曝|网暴|黑料|门事件|流出|不雅|福利姬"
    );

    private BeerParser() {
    }

    public static CategoryPage parseCategory(
            String html, String origin, int page, String expectedName
    ) {
        CategoryPage result = new CategoryPage();
        Set<String> seen = new LinkedHashSet<>();
        Matcher articles = ARTICLE.matcher(html);
        while (articles.find()) {
            String block = articles.group();
            Matcher idMatcher = ARCHIVE_ID.matcher(block);
            if (!idMatcher.find()) continue;
            String id = idMatcher.group(1);
            if (!seen.add(id)) continue;
            result.rawCount++;
            String cardText = cleanText(block);
            if (!cardText.contains(expectedName)) continue;

            String title = "";
            Matcher titleMatcher = H2.matcher(block);
            if (titleMatcher.find()) title = cleanText(titleMatcher.group(1));
            if (title.isEmpty()) title = "视频 " + id;
            if (!isAllowed(title + " " + cardText)) continue;

            String picture = firstGroup(IMAGE, block);
            String remarks = firstGroup(REMARKS, title).replaceAll("\\s+", "");
            result.items.add(new Video(
                    id, title, absoluteUrl(picture, origin), remarks
            ));
        }
        Matcher pageMatcher = PAGE_INFO.matcher(html);
        if (pageMatcher.find()) {
            result.pageCount = Math.max(1, Integer.parseInt(pageMatcher.group(2)));
        } else {
            result.pageCount = Math.max(1, page);
        }
        return result;
    }

    public static Detail parseDetail(
            String html, String origin, String videoId, Set<String> allowedCategories
    ) throws Exception {
        Matcher titleMatcher = H1.matcher(html);
        if (!titleMatcher.find()) throw new IllegalArgumentException("详情标题不存在");
        String title = cleanText(titleMatcher.group(1));
        if (title.isEmpty() || !isAllowed(title)) {
            throw new IllegalArgumentException("内容未通过分类过滤");
        }

        List<String> postCategories = new ArrayList<>();
        Matcher metaMatcher = POST_META.matcher(html);
        if (metaMatcher.find()) {
            Matcher categoryMatcher = CATEGORY_LINK.matcher(metaMatcher.group(1));
            while (categoryMatcher.find()) {
                String name = cleanText(categoryMatcher.group(1));
                if (!name.isEmpty()) postCategories.add(name);
            }
        }
        String typeName = "";
        List<String> playUrls = new ArrayList<>();
        Matcher players = PLAYER.matcher(html);
        while (players.find()) {
            String opening = players.group();
            if (typeName.isEmpty()) typeName = attr(opening, "data-video_type_name");
            String configText = attr(opening, "data-config");
            if (configText.isEmpty()) continue;
            JSONObject config = new JSONObject(configText);
            JSONObject video = config.optJSONObject("video");
            String playUrl = video == null ? "" : video.optString("url", "").trim();
            if (validPlayUrl(playUrl)) playUrls.add(playUrl);
        }
        for (String category : postCategories) {
            if (!isAllowed(category)) throw new IllegalArgumentException("内容未通过分类过滤");
        }
        boolean allowed = allowedCategories.contains(typeName);
        for (String category : postCategories) {
            if (allowedCategories.contains(category)) {
                allowed = true;
                if (!allowedCategories.contains(typeName)) typeName = category;
                break;
            }
        }
        if (!allowed) throw new IllegalArgumentException("详情不属于开放分类");
        if (playUrls.isEmpty()) throw new IllegalArgumentException("未找到可播放地址");

        String picture = "";
        Matcher imageMatcher = META_IMAGE.matcher(html);
        if (imageMatcher.find()) picture = attr(imageMatcher.group(), "content");
        String remarks = firstGroup(REMARKS, title).replaceAll("\\s+", "");
        Video video = new Video(videoId, title, absoluteUrl(picture, origin), remarks);
        TreeSet<Integer> episodes = new TreeSet<>();
        for (int episode = 1; episode <= playUrls.size(); episode++) episodes.add(episode);
        return new Detail(video, typeName, episodes, playUrls);
    }

    private static boolean validPlayUrl(String value) {
        if (value == null || value.isEmpty()) return false;
        if (!value.startsWith("https://") && !value.startsWith("http://")) return false;
        return value.contains(".m3u8") || value.contains(".mp4");
    }

    private static boolean isAllowed(String text) {
        return !DENIED.matcher(text == null ? "" : text).find();
    }

    private static String cleanText(String html) {
        return decodeHtml(html.replaceAll("<[^>]*>", " "))
                .replaceAll("\\s+", " ").trim();
    }

    private static String firstGroup(Pattern pattern, String text) {
        Matcher matcher = pattern.matcher(text);
        return matcher.find() ? decodeHtml(matcher.group(1)) : "";
    }

    private static String attr(String tag, String name) {
        Matcher matcher = TAG_ATTR.matcher(tag);
        while (matcher.find()) {
            if (!name.equalsIgnoreCase(matcher.group(1))) continue;
            String value = matcher.group(2);
            if (value == null) value = matcher.group(3);
            return decodeHtml(value == null ? "" : value);
        }
        return "";
    }

    private static String absoluteUrl(String value, String origin) {
        if (value == null) return "";
        String url = value.trim();
        if (url.startsWith("//")) return "https:" + url;
        if (url.startsWith("/")) return origin + url;
        return url;
    }

    private static String decodeHtml(String value) {
        if (value == null) return "";
        String result = value
                .replace("&amp;", "&")
                .replace("&quot;", "\"")
                .replace("&#34;", "\"")
                .replace("&#39;", "'")
                .replace("&apos;", "'")
                .replace("&lt;", "<")
                .replace("&gt;", ">")
                .replace("&nbsp;", " ");
        Matcher matcher = Pattern.compile("&#(x?)([0-9a-fA-F]+);").matcher(result);
        StringBuffer buffer = new StringBuffer();
        while (matcher.find()) {
            try {
                int radix = "x".equalsIgnoreCase(matcher.group(1)) ? 16 : 10;
                String replacement = new String(Character.toChars(
                        Integer.parseInt(matcher.group(2), radix)
                ));
                matcher.appendReplacement(buffer, Matcher.quoteReplacement(replacement));
            } catch (Exception ignored) {
                matcher.appendReplacement(buffer, Matcher.quoteReplacement(matcher.group()));
            }
        }
        matcher.appendTail(buffer);
        return buffer.toString();
    }

    public static final class Video {
        public final String id;
        public final String title;
        public final String picture;
        public final String remarks;

        Video(String id, String title, String picture, String remarks) {
            this.id = id;
            this.title = title;
            this.picture = picture;
            this.remarks = remarks;
        }
    }

    public static final class CategoryPage {
        public final List<Video> items = new ArrayList<>();
        public int pageCount = 1;
        public int rawCount;
    }

    public static final class Detail {
        public final Video video;
        public final String typeName;
        public final TreeSet<Integer> episodes;
        private final List<String> playUrls;

        Detail(
                Video video, String typeName, TreeSet<Integer> episodes,
                List<String> playUrls
        ) {
            this.video = video;
            this.typeName = typeName;
            this.episodes = episodes;
            this.playUrls = playUrls;
        }

        public String playUrl(int episode) {
            if (episode < 1 || episode > playUrls.size()) {
                throw new IllegalArgumentException("选集不存在");
            }
            return playUrls.get(episode - 1);
        }
    }
}
