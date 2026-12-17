package com.tvsource.hub51;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class Hub51Parser {
    private static final Pattern TRACK_ID = Pattern.compile("data-track(?:-item)?-id=\"(\\d+)\"");
    private static final Pattern CRD91_CARD = Pattern.compile(
            "<a\\b([^>]*)>([\\s\\S]*?)</a>", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern CRD91_HREF = Pattern.compile(
            "^/(duanju|manju|zhenrenju|shipin)/\\d+(?:-[^/]*)?/$", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern ITEM_TITLE = Pattern.compile(
            "\\bdata-track-item-name\\s*=\\s*[\"']([^\"']*)[\"']", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern TAG_ATTR = Pattern.compile(
            "([a-zA-Z_:][-\\w:.]*)\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)')"
    );
    private static final Pattern DATA_SRC = Pattern.compile(
            "\\bdata-src\\s*=\\s*[\"']([^\"']+)[\"']", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern SRC = Pattern.compile(
            "\\bsrc\\s*=\\s*[\"']([^\"']+)[\"']", Pattern.CASE_INSENSITIVE
    );
    private static final Pattern REMARKS = Pattern.compile(
            "(更新至\\s*\\d+\\s*集|更新中\\s*[·•]?\\s*\\d+\\s*集|全\\s*\\d+\\s*集|完结)"
    );
    private static final Pattern TOTAL = Pattern.compile("data-panel-total=\"(\\d+)\"");
    private static final Pattern SEARCH_PAGES = Pattern.compile("data-pages=\"(\\d+)\"");
    private static final Pattern SEARCH_TOTAL = Pattern.compile("data-search-result-count=\"(\\d+)\"");
    private static final Pattern YEAR = Pattern.compile("(19|20)\\d{2}");
    private static final Pattern DENIED = Pattern.compile(
            "未成年|幼女|儿童|萝莉|正太|学生|校园|童颜|少女|" +
            "强奸|乱伦|侵犯|凌辱|欺辱|暴力|血腥|" +
            "偷拍|偷窥|自拍|私拍|探花|嫖娼|卖淫|约炮|" +
            "人兽|兽交|换脸|网曝|网暴|黑料|门事件|流出|不雅|福利姬"
    );

    private Hub51Parser() {
    }

    public static CategoryPage parseCategory(String html, String origin, int page) {
        int pageSize = 27;
        int latest = html.indexOf("data-channel-panel=\"latest\"");
        String section = html;
        int total = 0;
        if (latest >= 0) {
            int end = html.indexOf("data-channel-panel=\"hot\"", latest);
            if (end < 0) end = html.indexOf("data-channel-panel=\"random\"", latest);
            if (end < 0) end = html.length();
            section = html.substring(latest, end);
            int tagEnd = section.indexOf('>');
            String opening = tagEnd > 0 ? section.substring(0, tagEnd + 1) : section;
            Matcher totalMatcher = TOTAL.matcher(opening);
            if (totalMatcher.find()) total = Integer.parseInt(totalMatcher.group(1));
        }
        CategoryPage result = parseListing(section, origin, page, pageSize);
        if (total > 0) {
            result.total = total;
            result.pageCount = Math.max(1, (total + pageSize - 1) / pageSize);
        }
        return result;
    }

    public static CategoryPage parseSearch(String html, String origin, int page) {
        CategoryPage result = parseListing(html, origin, page, 20);
        Matcher pagesMatcher = SEARCH_PAGES.matcher(html);
        if (pagesMatcher.find()) {
            result.pageCount = Math.max(1, Integer.parseInt(pagesMatcher.group(1)));
        }
        return result;
    }

    public static CategoryPage parseCrd91Category(
            String html, String origin, int page, String expectedCategory
    ) {
        return parseCrd91Cards(html, origin, page, expectedCategory);
    }

    public static CategoryPage parseCrd91Search(String html, String origin, int page) {
        return parseCrd91Cards(html, origin, page, "");
    }

    private static CategoryPage parseCrd91Cards(
            String html, String origin, int page, String expectedCategory
    ) {
        CategoryPage result = new CategoryPage();
        Set<String> seen = new LinkedHashSet<>();
        Matcher matcher = CRD91_CARD.matcher(html);
        while (matcher.find()) {
            String opening = matcher.group(1);
            String body = matcher.group(2);
            if (!"video".equalsIgnoreCase(attr(opening, "data-track-item-type"))) continue;
            String href = attr(opening, "href");
            Matcher hrefMatcher = CRD91_HREF.matcher(href);
            if (!hrefMatcher.find()) continue;
            String category = hrefMatcher.group(1).toLowerCase();
            if (!expectedCategory.isEmpty() && !expectedCategory.equals(category)) continue;
            String numericId = attr(opening, "data-track-item-id");
            if (!numericId.matches("\\d{1,10}") || !seen.add(category + "__" + numericId)) continue;
            String block = opening + body;
            result.rawCount++;
            if (!isAllowed(decodedText(block))) continue;

            String title = attr(opening, "data-track-item-name");
            if (title.isEmpty()) {
                Matcher titleMatcher = Pattern.compile("<h3\\b[^>]*>([\\s\\S]*?)</h3>").matcher(body);
                if (titleMatcher.find()) title = cleanText(titleMatcher.group(1));
            }
            if (title.isEmpty()) title = attr(body, "alt");
            if (title.isEmpty()) title = "短剧 " + numericId;

            String picture = firstGroup(DATA_SRC, block);
            if (picture.isEmpty()) {
                Matcher srcMatcher = SRC.matcher(body);
                while (srcMatcher.find()) {
                    String candidate = decodeHtml(srcMatcher.group(1));
                    if (!candidate.startsWith("data:")) {
                        picture = candidate;
                        break;
                    }
                }
            }
            String remarks = "";
            Matcher remarksMatcher = REMARKS.matcher(cleanText(body));
            if (remarksMatcher.find()) remarks = remarksMatcher.group(1).replaceAll("\\s+", "");
            String id = category + "__" + numericId;
            result.items.add(new Video(id, title, absoluteUrl(picture, origin), remarks, "", ""));
        }

        Matcher pagesMatcher = SEARCH_PAGES.matcher(html);
        if (pagesMatcher.find()) {
            result.pageCount = Math.max(1, Integer.parseInt(pagesMatcher.group(1)));
        } else {
            result.pageCount = result.rawCount >= 20 ? page + 1 : Math.max(1, page);
        }
        Matcher totalMatcher = SEARCH_TOTAL.matcher(html);
        if (totalMatcher.find()) result.total = Integer.parseInt(totalMatcher.group(1));
        return result;
    }

    private static CategoryPage parseListing(
            String html, String origin, int page, int pageSize
    ) {
        CategoryPage result = new CategoryPage();
        Matcher matcher = TRACK_ID.matcher(html);
        List<CardRef> refs = new ArrayList<>();
        while (matcher.find()) {
            int start = html.lastIndexOf("<div", matcher.start());
            int articleStart = html.lastIndexOf("<article", matcher.start());
            start = Math.max(start, articleStart);
            if (start < 0) start = matcher.start();
            refs.add(new CardRef(start, matcher.group(1)));
        }

        Set<String> seen = new LinkedHashSet<>();
        for (int index = 0; index < refs.size(); index++) {
            CardRef ref = refs.get(index);
            if (!seen.add(ref.id)) continue;
            int end = index + 1 < refs.size() ? refs.get(index + 1).start : html.length();
            if (end < ref.start) end = html.length();
            String block = html.substring(ref.start, end);
            result.rawCount++;
            if (!isAllowed(decodedText(block))) continue;

            int tagEnd = block.indexOf('>');
            String opening = tagEnd > 0 ? block.substring(0, tagEnd + 1) : block;
            String title = attr(opening, "data-track-title");
            if (title.isEmpty()) {
                Matcher titleMatcher = Pattern.compile(
                        "hg-drama-card__title[\\s\\S]*?<a\\b[^>]*>([\\s\\S]*?)</a>"
                ).matcher(block);
                if (titleMatcher.find()) title = cleanText(titleMatcher.group(1));
            }
            if (title.isEmpty()) title = firstGroup(ITEM_TITLE, block);
            if (title.isEmpty()) {
                Matcher titleMatcher = Pattern.compile("<h3\\b[^>]*>([\\s\\S]*?)</h3>").matcher(block);
                if (titleMatcher.find()) title = cleanText(titleMatcher.group(1));
            }
            if (title.isEmpty()) title = "短剧 " + ref.id;

            String picture = firstGroup(DATA_SRC, block);
            if (picture.isEmpty()) {
                Matcher srcMatcher = SRC.matcher(block);
                while (srcMatcher.find()) {
                    String candidate = decodeHtml(srcMatcher.group(1));
                    if (!candidate.contains("cover-placeholder") && !candidate.startsWith("data:")) {
                        picture = candidate;
                        break;
                    }
                }
            }

            String remarks = "";
            Matcher remarksMatcher = REMARKS.matcher(cleanText(block));
            if (remarksMatcher.find()) remarks = remarksMatcher.group(1).replaceAll("\\s+", "");

            Video video = new Video(ref.id, title, absoluteUrl(picture, origin), remarks, "", "");
            result.items.add(video);
        }

        if (result.pageCount <= 0) {
            Matcher pagesMatcher = SEARCH_PAGES.matcher(html);
            if (pagesMatcher.find()) {
                result.pageCount = Math.max(1, Integer.parseInt(pagesMatcher.group(1)));
            } else {
                result.pageCount = result.rawCount >= pageSize ? page + 1 : Math.max(1, page);
            }
        }
        return result;
    }

    public static Detail parseHuangTaoDetail(String html, String origin) throws Exception {
        return parseEpisodeDetail(html, origin, "ninePlayData", "");
    }

    public static Detail parseCrd91Detail(
            String html, String origin, String videoId
    ) throws Exception {
        return parseEpisodeDetail(html, origin, "playInitialData", videoId);
    }

    private static Detail parseEpisodeDetail(
            String html, String origin, String initialDataId, String overrideVideoId
    ) throws Exception {
        JSONObject data = initialJson(html, initialDataId);
        String id = data.optString("id", "");
        if (!id.matches("\\d+")) throw new IllegalArgumentException("详情缺少视频 ID");
        String title = data.optString("title", "").trim();
        if (title.isEmpty()) throw new IllegalArgumentException("详情缺少标题");
        String description = data.optString("description", "");
        JSONObject tracking = data.optJSONObject("tracking");
        String tags = tracking == null ? "" : tracking.optString("drama_tag_name", "");
        String typeName = tracking == null ? "" : tracking.optString("drama_type_name", "");
        if (!isAllowed(title + " " + description + " " + tags)) {
            throw new IllegalArgumentException("该内容未通过当前分类过滤");
        }

        Video video = new Video(
                overrideVideoId == null || overrideVideoId.isEmpty() ? id : overrideVideoId,
                title,
                absoluteUrl(data.optString("poster", ""), origin),
                data.optString("epCount", ""),
                tags,
                description
        );
        JSONArray episodesData = data.optJSONArray("eps");
        if (episodesData != null && episodesData.length() > 0) {
            JSONObject firstEpisode = episodesData.optJSONObject(0);
            if (firstEpisode != null) video.year = firstMatch(YEAR, firstEpisode.optString("meta", ""));
        }

        TreeSet<Integer> episodes = new TreeSet<>();
        if (episodesData != null) {
            for (int index = 0; index < episodesData.length(); index++) {
                JSONObject episode = episodesData.optJSONObject(index);
                int number = episode == null ? 0 : episode.optInt("n", 0);
                if (number > 0 && number <= 500) episodes.add(number);
            }
        }
        int totalEpisodes = data.optInt("epTotal", 0);
        if (episodes.isEmpty() && totalEpisodes > 0) {
            int limit = Math.min(totalEpisodes, 500);
            for (int episode = 1; episode <= limit; episode++) episodes.add(episode);
        }
        if (episodes.isEmpty()) episodes.add(1);
        return new Detail(video, typeName, episodes);
    }

    public static Detail parseDetail(String html, String origin) throws Exception {
        JSONObject data = initialJson(html, "videoInitialData");
        String id = data.optString("id", "");
        if (!id.matches("\\d+")) throw new IllegalArgumentException("详情缺少视频 ID");
        String title = data.optString("title", "").trim();
        if (title.isEmpty()) throw new IllegalArgumentException("详情缺少标题");
        String description = data.optString("description", "");
        JSONArray tagsArray = data.optJSONArray("tags");
        List<String> tags = new ArrayList<>();
        if (tagsArray != null) {
            for (int index = 0; index < tagsArray.length(); index++) {
                String tag = tagsArray.optString(index, "").trim();
                if (!tag.isEmpty()) tags.add(tag);
            }
        }
        if (!isAllowed(title + " " + description + " " + join(tags))) {
            throw new IllegalArgumentException("该内容未通过当前分类过滤");
        }

        Video video = new Video(
                id,
                title,
                absoluteUrl(firstNonEmpty(data.optString("posterSrc", ""), data.optString("coverSrc", "")), origin),
                data.optString("episode", ""),
                join(tags),
                description
        );
        video.year = firstMatch(YEAR, data.optString("time", ""));

        String typeName = "";
        JSONArray breadcrumb = data.optJSONArray("breadcrumb");
        if (breadcrumb != null && breadcrumb.length() > 0) {
            typeName = breadcrumb.optJSONObject(0).optString("name", "");
        }
        if (typeName.isEmpty()) {
            JSONObject trackingVideo = data.optJSONObject("trackingVideo");
            if (trackingVideo != null) typeName = trackingVideo.optString("video_type_name", "");
        }

        TreeSet<Integer> episodes = new TreeSet<>();
        collectEpisodeKeys(data.optJSONObject("episodeDurationLabels"), episodes);
        collectEpisodeKeys(data.optJSONObject("trackingEpisodes"), episodes);
        collectEpisodeKeys(data.optJSONObject("epPlaySrcs"), episodes);
        JSONObject tracking = data.optJSONObject("tracking");
        int totalEpisodes = tracking == null ? 0 : tracking.optInt("total_episode", 0);
        if (episodes.isEmpty() && totalEpisodes > 0) {
            int limit = Math.min(totalEpisodes, 500);
            for (int episode = 1; episode <= limit; episode++) episodes.add(episode);
        }
        if (episodes.isEmpty()) episodes.add(1);
        return new Detail(video, typeName, episodes);
    }

    private static void collectEpisodeKeys(JSONObject object, Set<Integer> episodes) {
        if (object == null) return;
        Iterator<String> keys = object.keys();
        while (keys.hasNext()) {
            String key = keys.next();
            try {
                int episode = Integer.parseInt(key);
                if (episode > 0 && episode <= 500) episodes.add(episode);
            } catch (NumberFormatException ignored) {
            }
        }
    }

    public static String parsePlay(String json) throws Exception {
        JSONObject root = new JSONObject(json);
        if (root.optInt("status", 0) != 1) {
            throw new IllegalArgumentException(root.optString("msg", "播放接口返回失败"));
        }
        JSONObject data = root.optJSONObject("data");
        if (data == null) throw new IllegalArgumentException("播放接口缺少数据");
        String url = data.optString("video_url", "").trim();
        if (!url.startsWith("https://") && !url.startsWith("http://")) {
            String api = data.optString("video_api", "");
            if (!api.isEmpty()) throw new IllegalArgumentException("该线路使用暂不支持的播放接口");
            throw new IllegalArgumentException("播放接口未返回视频地址");
        }
        return url;
    }

    public static String parseHuangTaoPlay(String json) throws Exception {
        JSONObject root = new JSONObject(json);
        if (root.optInt("status", 0) != 1) {
            throw new IllegalArgumentException(root.optString("msg", "播放接口返回失败"));
        }
        JSONObject data = root.optJSONObject("data");
        if (data == null) throw new IllegalArgumentException("播放接口缺少数据");
        String url = data.optString("src", "").trim();
        if (url.isEmpty()) {
            JSONObject streams = data.optJSONObject("streams");
            if (streams != null) url = streams.optString("main", "").trim();
        }
        if (!url.startsWith("https://") && !url.startsWith("http://")) {
            throw new IllegalArgumentException("播放接口未返回视频地址");
        }
        return url;
    }

    private static JSONObject initialJson(String html, String id) throws Exception {
        Pattern pattern = Pattern.compile(
                "<script\\b[^>]*\\bid=[\"']" + Pattern.quote(id) + "[\"'][^>]*>",
                Pattern.CASE_INSENSITIVE
        );
        Matcher matcher = pattern.matcher(html);
        if (!matcher.find()) throw new IllegalArgumentException("详情数据不存在");
        int start = matcher.end();
        int end = html.indexOf("</script>", start);
        if (end < 0) throw new IllegalArgumentException("详情数据不完整");
        return new JSONObject(html.substring(start, end).trim());
    }

    private static boolean isAllowed(String text) {
        return !DENIED.matcher(text).find();
    }

    private static String decodedText(String html) {
        return decodeHtml(html);
    }

    private static String cleanText(String html) {
        return decodeHtml(html.replaceAll("<[^>]*>", " ")).replaceAll("\\s+", " ").trim();
    }

    private static String firstGroup(Pattern pattern, String text) {
        Matcher matcher = pattern.matcher(text);
        return matcher.find() ? decodeHtml(matcher.group(1)) : "";
    }

    private static String firstMatch(Pattern pattern, String text) {
        Matcher matcher = pattern.matcher(text);
        return matcher.find() ? matcher.group() : "";
    }

    private static String firstNonEmpty(String first, String second) {
        return first != null && !first.isEmpty() ? first : (second == null ? "" : second);
    }

    private static String join(List<String> values) {
        StringBuilder result = new StringBuilder();
        for (String value : values) {
            if (result.length() > 0) result.append(',');
            result.append(value);
        }
        return result.toString();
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
                int codePoint = Integer.parseInt(matcher.group(2), radix);
                String replacement = new String(Character.toChars(codePoint));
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
        public final String tags;
        public final String description;
        public String year = "";

        Video(String id, String title, String picture, String remarks, String tags, String description) {
            this.id = id;
            this.title = title;
            this.picture = picture;
            this.remarks = remarks;
            this.tags = tags;
            this.description = description;
        }
    }

    public static final class CategoryPage {
        public List<Video> items = new ArrayList<>();
        public int pageCount = 0;
        public int total = 0;
        public int rawCount = 0;
    }

    public static final class Detail {
        public final Video video;
        public final String typeName;
        public final TreeSet<Integer> episodes;

        Detail(Video video, String typeName, TreeSet<Integer> episodes) {
            this.video = video;
            this.typeName = typeName;
            this.episodes = episodes;
        }
    }

    private static final class CardRef {
        final int start;
        final String id;

        CardRef(int start, String id) {
            this.start = start;
            this.id = id;
        }
    }
}
