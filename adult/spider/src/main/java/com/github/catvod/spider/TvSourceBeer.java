package com.github.catvod.spider;

import android.content.Context;
import android.util.Log;

import com.github.catvod.crawler.Spider;
import com.tvsource.beer.BeerParser;
import com.tvsource.hub51.Hub51Http;

import org.json.JSONArray;
import org.json.JSONObject;

import java.net.URL;
import java.net.URLEncoder;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

public class TvSourceBeer extends Spider {
    private static final String TAG = "TvSourceBeer";
    private static final String DEFAULT_SITE = "https://beer.nsgztdfs.cc";
    private static final Category[] CATEGORIES = new Category[] {
            new Category("cbdj", "AI成人短剧"),
            new Category("51djc", "51原创短剧"),
            new Category("jpdm", "精品动漫"),
            new Category("ysyl", "成人视频"),
            new Category("yczq", "51原创"),
            new Category("snsn", "骚男骚女"),
            new Category("dcbq", "擦边撩骚"),
            new Category("zzs", "性爱技巧"),
            new Category("mrds", "每日大赛"),
            new Category("whhj", "网黄合集"),
            new Category("mrdg", "吃瓜榜单"),
            new Category("qghj", "瓜友点播"),
            new Category("rdsj", "热门大瓜"),
            new Category("bkdg", "必看大瓜"),
            new Category("lldd", "伦理道德"),
            new Category("thjx", "探花精选"),
            new Category("xsxy", "学生校园"),
            new Category("whhl", "网红黑料"),
            new Category("ldcg", "领导干部"),
            new Category("rrcg", "人人吃瓜"),
    };

    private String site = DEFAULT_SITE;
    private String baseUrl = DEFAULT_SITE;
    private boolean imageProxy;
    private Hub51Http http;

    @Override
    public void init(Context context, String extend) throws Exception {
        http = new Hub51Http();
        String value = extend == null ? "" : extend.trim();
        if (value.startsWith("{")) {
            JSONObject options = new JSONObject(value);
            site = origin(options.optString("site", DEFAULT_SITE));
            baseUrl = trimTrailingSlash(options.optString("base", site));
            imageProxy = options.optBoolean("imageProxy", false);
        } else if (!value.isEmpty()) {
            baseUrl = trimTrailingSlash(value);
            site = DEFAULT_SITE;
        }
        if (baseUrl.isEmpty()) baseUrl = site;
    }

    @Override
    public String homeContent(boolean filter) throws Exception {
        JSONArray classes = new JSONArray();
        for (Category category : CATEGORIES) {
            JSONObject item = new JSONObject();
            item.put("type_id", category.path);
            item.put("type_name", category.name);
            classes.put(item);
        }
        JSONObject result = new JSONObject();
        result.put("class", classes);
        try {
            BeerParser.CategoryPage page = fetchCategory(CATEGORIES[0], 1);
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
            BeerParser.CategoryPage page = fetchCategory(CATEGORIES[0], 1);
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
            BeerParser.CategoryPage page = fetchCategory(category, pageNumber);
            result.put("pagecount", Math.max(1, page.pageCount));
            result.put("limit", Math.max(1, page.items.size()));
            result.put("total", 0);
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
            BeerParser.Detail detail = fetchDetail(videoId);
            JSONObject vod = videoJson(detail.video);
            vod.put("type_name", detail.typeName);
            if (detail.episodes.size() > 1) {
                vod.put("vod_remarks", "更新至" + detail.episodes.last() + "集");
            }
            vod.put("vod_play_from", "51吃瓜");
            StringBuilder playUrl = new StringBuilder();
            for (Integer episode : detail.episodes) {
                if (playUrl.length() > 0) playUrl.append('#');
                playUrl.append("第").append(episode).append("集$")
                        .append(videoId).append(':').append(episode);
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
        return emptySearch();
    }

    @Override
    public String searchContent(String key, boolean quick, String pg) throws Exception {
        return emptySearch();
    }

    @Override
    public String playerContent(String flag, String id, List<String> vipFlags) throws Exception {
        JSONObject result = new JSONObject();
        try {
            String[] parts = id == null ? new String[0] : id.split(":", 2);
            if (parts.length == 0) throw new IllegalArgumentException("缺少播放 ID");
            String videoId = requireVideoId(parts[0]);
            int episode = parts.length > 1 ? positiveInt(parts[1], 1) : 1;
            BeerParser.Detail detail = fetchDetail(videoId);
            String playUrl = detail.playUrl(episode);
            JSONObject headers = new JSONObject();
            headers.put("User-Agent", Hub51Http.USER_AGENT);
            headers.put("Referer", referer(videoId));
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

    private BeerParser.CategoryPage fetchCategory(Category category, int page) throws Exception {
        String url = baseUrl + "/category/" + category.path + "/"
                + (page > 1 ? page + "/" : "");
        Hub51Http.Response response = http.get(url, site + "/");
        if (response.status != 200) throw new IllegalArgumentException("分类 HTTP " + response.status);
        return BeerParser.parseCategory(
                response.body, site, page, category.name
        );
    }

    private BeerParser.Detail fetchDetail(String videoId) throws Exception {
        String referer = referer(videoId);
        Hub51Http.Response response = http.get(baseUrl + "/video/" + videoId + "/", referer);
        if (response.status != 200) throw new IllegalArgumentException("详情 HTTP " + response.status);
        return BeerParser.parseDetail(
                response.body, site, videoId, allowedCategoryNames()
        );
    }

    private Set<String> allowedCategoryNames() {
        Set<String> names = new LinkedHashSet<>();
        for (Category category : CATEGORIES) names.add(category.name);
        return names;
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

    private String referer(String videoId) {
        return site + "/archives/" + videoId + "/";
    }

    private JSONArray videosJson(List<BeerParser.Video> videos) throws Exception {
        JSONArray array = new JSONArray();
        for (BeerParser.Video video : videos) array.put(videoJson(video));
        return array;
    }

    private JSONObject videoJson(BeerParser.Video video) throws Exception {
        JSONObject item = new JSONObject();
        item.put("vod_id", video.id);
        item.put("vod_name", video.title);
        item.put("vod_pic", imageUrl(video.picture));
        item.put("vod_remarks", video.remarks);
        return item;
    }

    private Category findCategory(String path) {
        for (Category category : CATEGORIES) {
            if (category.path.equals(path)) return category;
        }
        throw new IllegalArgumentException("未知分类");
    }

    private String requireVideoId(String value) {
        String id = value == null ? "" : value.trim();
        if (!id.matches("\\d{1,10}")) throw new IllegalArgumentException("视频 ID 无效");
        return id;
    }

    private static String emptySearch() throws Exception {
        JSONObject result = new JSONObject();
        result.put("page", 1);
        result.put("pagecount", 1);
        result.put("list", new JSONArray());
        return result.toString();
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
        return message == null || message.isEmpty()
                ? "51吃瓜请求失败，请稍后重试" : message;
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
}
