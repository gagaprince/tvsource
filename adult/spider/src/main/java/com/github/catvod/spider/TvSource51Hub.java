package com.github.catvod.spider;

import android.content.Context;
import android.util.Log;

import com.github.catvod.crawler.Spider;
import com.tvsource.hub51.Hub51Http;
import com.tvsource.hub51.Hub51Parser;

import org.json.JSONArray;
import org.json.JSONObject;

import java.net.URL;
import java.net.URLEncoder;
import java.util.HashMap;
import java.util.List;

public class TvSource51Hub extends Spider {
    private static final String TAG = "TvSource51Hub";
    private static final String DEFAULT_SITE = "https://51djweb.com";
    private static final String CRD91_DEFAULT_SITE = "https://thu.elqpbtlo.cc";
    private static final Category[] CATEGORIES = new Category[] {
            new Category("ai-duanju", "AI成人短剧"),
            new Category("51-yuanchuang", "51原创"),
            new Category("ai-manju", "AI成人漫剧"),
            new Category("ai-mogai", "AI魔改"),
    };
    private static final Category[] HUANGTAO_CATEGORIES = new Category[] {
            new Category("ai-duanju", "AI短剧"),
            new Category("ai-manju", "AI漫剧"),
            new Category("ai-mogai", "AI魔改"),
            new Category("ai-meinv", "AI美女"),
    };
    private static final Category[] CRD91_CATEGORIES = new Category[] {
            new Category("duanju", "成人短剧"),
            new Category("manju", "成人漫剧"),
            new Category("zhenrenju", "真人剧"),
            new Category("shipin", "成人视频"),
    };

    private String site = defaultSite();
    private String baseUrl = defaultSite();
    private boolean imageProxy;
    private Hub51Http http;

    protected String provider() {
        return "hub51";
    }

    private boolean isHuangTao() {
        return "huangtao".equals(provider());
    }

    private boolean isCrd91() {
        return "crd91".equals(provider());
    }

    private String defaultSite() {
        return isCrd91() ? CRD91_DEFAULT_SITE : DEFAULT_SITE;
    }

    private Category[] categories() {
        if (isHuangTao()) return HUANGTAO_CATEGORIES;
        if (isCrd91()) return CRD91_CATEGORIES;
        return CATEGORIES;
    }

    @Override
    public void init(Context context, String extend) throws Exception {
        http = new Hub51Http();
        String defaultSite = defaultSite();
        String value = extend == null ? "" : extend.trim();
        if (value.startsWith("{")) {
            JSONObject options = new JSONObject(value);
            site = origin(options.optString("site", defaultSite));
            baseUrl = trimTrailingSlash(options.optString("base", site));
            imageProxy = options.optBoolean("imageProxy", false);
        } else if (!value.isEmpty()) {
            baseUrl = trimTrailingSlash(value);
            site = origin(defaultSite);
        }
        if (baseUrl.isEmpty()) baseUrl = site;
    }

    @Override
    public String homeContent(boolean filter) throws Exception {
        JSONArray classes = new JSONArray();
        for (Category category : categories()) {
            JSONObject item = new JSONObject();
            item.put("type_id", category.path);
            item.put("type_name", category.name);
            classes.put(item);
        }
        JSONObject result = new JSONObject();
        result.put("class", classes);
        try {
            Hub51Parser.CategoryPage page = fetchCategory(categories()[0].path, 1);
            result.put("list", videosJson(page.items));
        } catch (Exception error) {
            logFailure("home", error);
            result.put("list", new JSONArray());
        }
        return result.toString();
    }

    @Override
    public String homeVideoContent() throws Exception {
        JSONObject result = new JSONObject();
        try {
            Hub51Parser.CategoryPage page = fetchCategory(categories()[0].path, 1);
            result.put("list", videosJson(page.items));
        } catch (Exception error) {
            logFailure("homeVideo", error);
            result.put("list", new JSONArray());
        }
        return result.toString();
    }

    @Override
    public String categoryContent(
            String tid, String pg, boolean filter, HashMap<String, String> extend
    ) throws Exception {
        int pageNumber = positiveInt(pg, 1);
        JSONObject result = new JSONObject();
        result.put("page", pageNumber);
        try {
            Category category = findCategory(tid);
            Hub51Parser.CategoryPage page = fetchCategory(category.path, pageNumber);
            result.put("pagecount", Math.max(1, page.pageCount));
            result.put("limit", Math.max(1, page.items.size()));
            result.put("total", page.total);
            result.put("list", videosJson(page.items));
        } catch (Exception error) {
            logFailure("category", error);
            result.put("pagecount", 1);
            result.put("limit", 0);
            result.put("total", 0);
            result.put("list", new JSONArray());
            result.put("msg", friendly(error));
        }
        return result.toString();
    }

    @Override
    public String detailContent(List<String> ids) throws Exception {
        JSONObject result = new JSONObject();
        try {
            if (ids == null || ids.isEmpty()) throw new IllegalArgumentException("缺少视频 ID");
            String videoId = requireVideoId(ids.get(0));
            Hub51Http.Response response = http.get(videoUrl(videoId), referer(videoId));
            if (response.status != 200) throw new IllegalArgumentException("详情 HTTP " + response.status);
            Hub51Parser.Detail detail;
            if (isCrd91()) {
                detail = Hub51Parser.parseCrd91Detail(response.body, site, videoId);
            } else if (isHuangTao()) {
                detail = Hub51Parser.parseHuangTaoDetail(response.body, site);
            } else {
                detail = Hub51Parser.parseDetail(response.body, site);
            }

            JSONObject vod = videoJson(detail.video);
            vod.put("vod_year", detail.video.year);
            vod.put("vod_tag", detail.video.tags);
            vod.put("vod_content", detail.video.description);
            vod.put("type_name", detail.typeName);
            if (detail.episodes.size() > 1) {
                vod.put("vod_remarks", "更新至" + detail.episodes.last() + "集");
            }
            vod.put("vod_play_from", providerName());
            StringBuilder playUrl = new StringBuilder();
            for (Integer episode : detail.episodes) {
                if (playUrl.length() > 0) playUrl.append('#');
                playUrl.append("第").append(episode).append("集$")
                        .append(detail.video.id).append(':').append(episode);
            }
            vod.put("vod_play_url", playUrl.toString());
            JSONArray list = new JSONArray();
            list.put(vod);
            result.put("list", list);
        } catch (Exception error) {
            logFailure("detail", error);
            result.put("list", new JSONArray());
            result.put("msg", friendly(error));
        }
        return result.toString();
    }

    @Override
    public String searchContent(String key, boolean quick) throws Exception {
        return searchContent(key, quick, "1");
    }

    @Override
    public String searchContent(String key, boolean quick, String pg) throws Exception {
        int pageNumber = positiveInt(pg, 1);
        JSONObject result = new JSONObject();
        result.put("page", pageNumber);
        try {
            String keyword = key == null ? "" : key.trim();
            if (keyword.isEmpty()) throw new IllegalArgumentException("请输入搜索关键词");
            String encoded = URLEncoder.encode(keyword, "UTF-8").replace("+", "%20");
            String url = baseUrl + "/search/video/" + encoded + "/"
                    + (pageNumber > 1 ? pageNumber + "/" : "");
            Hub51Http.Response response = http.get(url, site + "/");
            if (response.status != 200) throw new IllegalArgumentException("搜索 HTTP " + response.status);
            Hub51Parser.CategoryPage page = isCrd91()
                    ? Hub51Parser.parseCrd91Search(response.body, site, pageNumber)
                    : Hub51Parser.parseSearch(response.body, site, pageNumber);
            result.put("pagecount", Math.max(1, page.pageCount));
            result.put("limit", Math.max(1, page.items.size()));
            result.put("total", page.total);
            result.put("list", videosJson(page.items));
        } catch (Exception error) {
            logFailure("search", error);
            result.put("pagecount", 1);
            result.put("list", new JSONArray());
            result.put("msg", friendly(error));
        }
        return result.toString();
    }

    @Override
    public String playerContent(String flag, String id, List<String> vipFlags) throws Exception {
        JSONObject result = new JSONObject();
        try {
            String[] parts = id == null ? new String[0] : id.split(":", 2);
            if (parts.length == 0) throw new IllegalArgumentException("缺少播放 ID");
            String videoRef = requireVideoId(parts[0]);
            String videoId = numericVideoId(videoRef);
            int episode = parts.length > 1 ? positiveInt(parts[1], 1) : 1;
            String url = isHuangTao() || isCrd91()
                    ? baseUrl + "/api/videos/" + videoId + "/play?ep=" + episode
                    : baseUrl + "/api/videos/" + videoId + "/play?ep=" + episode + "&page_texts=0";
            Hub51Http.Response response = http.get(url, referer(videoRef));
            if (response.status != 200) throw new IllegalArgumentException("播放接口 HTTP " + response.status);
            String playUrl = isHuangTao() || isCrd91()
                    ? Hub51Parser.parseHuangTaoPlay(response.body)
                    : Hub51Parser.parsePlay(response.body);

            JSONObject headers = new JSONObject();
            headers.put("User-Agent", Hub51Http.USER_AGENT);
            headers.put("Referer", referer(videoRef));
            result.put("parse", 0);
            result.put("url", playUrl);
            result.put("header", headers);
        } catch (Exception error) {
            logFailure("player", error);
            result.put("parse", 0);
            result.put("code", 0);
            result.put("msg", friendly(error));
        }
        return result.toString();
    }

    private Hub51Parser.CategoryPage fetchCategory(String path, int page) throws Exception {
        String pagePath = page > 1
                ? (isCrd91() ? "page/" + page + "/" : page + "/")
                : "";
        String url = baseUrl + "/" + path + "/" + pagePath;
        Hub51Http.Response response = http.get(url, site + "/");
        if (response.status != 200) throw new IllegalArgumentException("分类 HTTP " + response.status);
        if (isCrd91()) {
            return Hub51Parser.parseCrd91Category(response.body, site, page, path);
        }
        return Hub51Parser.parseCategory(response.body, site, page);
    }

    private String imageUrl(String picture) {
        if (!imageProxy || picture == null || picture.isEmpty()) return picture;
        try {
            return baseUrl + "/image?url="
                    + URLEncoder.encode(picture, "UTF-8").replace("+", "%20");
        } catch (Exception ignored) {
            return picture;
        }
    }

    private String videoUrl(String videoId) {
        if (isCrd91()) {
            VideoRef ref = splitVideoRef(videoId);
            return baseUrl + "/video/" + ref.category + "/" + ref.id + "/";
        }
        return baseUrl + "/video/" + videoId + "/";
    }

    private String referer(String videoId) {
        if (isCrd91()) {
            VideoRef ref = splitVideoRef(videoId);
            return site + "/" + ref.category + "/" + ref.id + "/";
        }
        return site + "/video/" + videoId + "/";
    }

    private JSONArray videosJson(List<Hub51Parser.Video> videos) throws Exception {
        JSONArray array = new JSONArray();
        for (Hub51Parser.Video video : videos) array.put(videoJson(video));
        return array;
    }

    private JSONObject videoJson(Hub51Parser.Video video) throws Exception {
        JSONObject item = new JSONObject();
        item.put("vod_id", video.id);
        item.put("vod_name", video.title);
        item.put("vod_pic", imageUrl(video.picture));
        item.put("vod_remarks", video.remarks);
        return item;
    }

    private Category findCategory(String path) {
        for (Category category : categories()) {
            if (category.path.equals(path)) return category;
        }
        throw new IllegalArgumentException("未知分类");
    }

    private String requireVideoId(String value) {
        String id = value == null ? "" : value.trim();
        if (isCrd91()) {
            if (!id.matches("(duanju|manju|zhenrenju|shipin)__\\d{1,10}")) {
                throw new IllegalArgumentException("视频 ID 无效");
            }
            return id;
        }
        if (!id.matches("\\d{1,10}")) throw new IllegalArgumentException("视频 ID 无效");
        return id;
    }

    private String numericVideoId(String value) {
        return isCrd91() ? splitVideoRef(value).id : value;
    }

    private static VideoRef splitVideoRef(String value) {
        int separator = value == null ? -1 : value.indexOf("__");
        if (separator <= 0 || separator + 2 >= value.length()) {
            throw new IllegalArgumentException("视频 ID 无效");
        }
        return new VideoRef(value.substring(0, separator), value.substring(separator + 2));
    }

    private static int positiveInt(String value, int fallback) {
        try {
            return Math.max(1, Integer.parseInt(value));
        } catch (Exception ignored) {
            return fallback;
        }
    }

    private static String origin(String value) throws Exception {
        URL url = new URL(value);
        if (!"https".equals(url.getProtocol()) && !"http".equals(url.getProtocol())) {
            throw new IllegalArgumentException("站点地址协议无效");
        }
        int port = url.getPort();
        return url.getProtocol() + "://" + url.getHost() + (port > 0 ? ":" + port : "");
    }

    private static String trimTrailingSlash(String value) {
        String result = value == null ? "" : value.trim();
        while (result.endsWith("/")) result = result.substring(0, result.length() - 1);
        return result;
    }

    private String friendly(Exception error) {
        String message = error.getMessage();
        String fallback;
        if (isCrd91()) fallback = "91短剧请求失败，请稍后重试";
        else if (isHuangTao()) fallback = "黄桃短剧请求失败，请稍后重试";
        else fallback = "51短剧请求失败，请稍后重试";
        return message == null || message.isEmpty() ? fallback : message;
    }

    private String providerName() {
        if (isCrd91()) return "91短剧";
        if (isHuangTao()) return "黄桃短剧";
        return "51短剧";
    }

    private static void logFailure(String operation, Exception error) {
        Log.w(TAG, operation + " failed: " + error.getClass().getSimpleName());
    }

    private static final class Category {
        final String path;
        final String name;

        Category(String path, String name) {
            this.path = path;
            this.name = name;
        }
    }

    private static final class VideoRef {
        final String category;
        final String id;

        VideoRef(String category, String id) {
            this.category = category;
            this.id = id;
        }
    }
}
