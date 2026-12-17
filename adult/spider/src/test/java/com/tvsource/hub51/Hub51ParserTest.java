package com.tvsource.hub51;

import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;

public final class Hub51ParserTest {
    private Hub51ParserTest() {
    }

    public static void main(String[] args) throws Exception {
        syntheticTests();
        if (args.length == 3 && !"--live".equals(args[0])) {
            fixtureTests(args[0], args[1], args[2]);
        } else if (args.length >= 1 && "--live".equals(args[0])) {
            liveTests(args.length > 1 ? args[1] : "15017");
        }
        System.out.println("Hub51ParserTest OK");
    }

    private static void syntheticTests() throws Exception {
        String category = "<html><div data-channel-panel=\"latest\" data-panel-total=\"2\">"
                + "<div class=\"hg-drama-card\" data-track-id=\"100\" "
                + "data-track-title=\"正常&amp;短剧\">"
                + "<img data-src=\"https://img.example.com/100.jpg\">"
                + "<span class=\"hg-drama-card__episode\">更新至2集</span>"
                + "<a class=\"hg-tag\" href=\"/tag/qihuan/\">奇幻</a></div>"
                + "<div class=\"hg-drama-card\" data-track-id=\"200\" "
                + "data-track-title=\"排除短剧\">"
                + "<span class=\"hg-tag\">乱伦</span></div>"
                + "</div><div data-channel-panel=\"hot\"></div></html>";
        Hub51Parser.CategoryPage page = Hub51Parser.parseCategory(
                category, "https://51djweb.com", 1
        );
        require(page.rawCount == 2, "two raw cards expected");
        require(page.items.size() == 1, "denied card should be removed");
        require(page.items.get(0).id.equals("100"), "allowed card ID expected");
        require(page.items.get(0).title.equals("正常&短剧"), "HTML entity should be decoded");
        require(page.items.get(0).picture.equals("https://img.example.com/100.jpg"), "picture expected");
        require(page.items.get(0).remarks.equals("更新至2集"), "remarks expected");
        require(page.total == 2 && page.pageCount == 1, "total and page count expected");

        String detail = "<script id=\"videoInitialData\" type=\"application/json\">"
                + "{\"id\":\"100\",\"title\":\"正常短剧\",\"posterSrc\":\"/cover.jpg\","
                + "\"description\":\"公开简介\",\"tags\":[\"奇幻\"],\"time\":\"2026-12-17\","
                + "\"breadcrumb\":[{\"name\":\"AI成人短剧\"}],"
                + "\"episodeDurationLabels\":{\"1\":\"1:00\",\"2\":\"1:30\"},"
                + "\"tracking\":{\"total_episode\":2}}</script>";
        Hub51Parser.Detail parsed = Hub51Parser.parseDetail(detail, "https://51djweb.com");
        require(parsed.video.id.equals("100"), "detail ID expected");
        require(parsed.video.picture.equals("https://51djweb.com/cover.jpg"), "relative cover expected");
        require(parsed.video.year.equals("2026"), "year expected");
        require(parsed.episodes.size() == 2 && parsed.episodes.last() == 2, "episodes expected");

        String deniedDetail = detail.replace("公开简介", "涉及乱伦情节");
        boolean rejected = false;
        try {
            Hub51Parser.parseDetail(deniedDetail, "https://51djweb.com");
        } catch (IllegalArgumentException error) {
            rejected = true;
        }
        require(rejected, "denied detail should be rejected");

        String play = "{\"status\":1,\"data\":{\"video_url\":"
                + "\"https://cdn.example.com/index.m3u8?auth_key=test\"}}";
        require(Hub51Parser.parsePlay(play).startsWith("https://cdn.example.com/"), "play URL expected");
    }

    private static void fixtureTests(
            String categoryPath, String detailPath, String playPath
    ) throws Exception {
        Hub51Parser.CategoryPage page = Hub51Parser.parseCategory(
                readFile(categoryPath), "https://51djweb.com", 1
        );
        Hub51Parser.Detail detail = Hub51Parser.parseDetail(
                readFile(detailPath), "https://51djweb.com"
        );
        String playUrl = Hub51Parser.parsePlay(readFile(playPath));
        require(page.rawCount > 0, "fixture category cards expected");
        require(!detail.episodes.isEmpty(), "fixture episodes expected");
        require(playUrl.startsWith("http"), "fixture play URL expected");
        System.out.println("fixtures: raw=" + page.rawCount + " visible=" + page.items.size()
                + " episodes=" + detail.episodes.size());
    }

    private static void liveTests(String videoId) throws Exception {
        Hub51Http http = new Hub51Http();
        String origin = "https://51djweb.com";
        Hub51Http.Response categoryResponse = http.get(origin + "/ai-duanju/", origin + "/");
        require(categoryResponse.status == 200, "live category HTTP " + categoryResponse.status);
        Hub51Parser.CategoryPage page = Hub51Parser.parseCategory(categoryResponse.body, origin, 1);
        System.out.println("live category: raw=" + page.rawCount + " visible=" + page.items.size()
                + " total=" + page.total + " pages=" + page.pageCount);
        int pictures = 0;
        for (Hub51Parser.Video video : page.items) if (!video.picture.isEmpty()) pictures++;
        System.out.println("live category pictures=" + pictures);

        Hub51Http.Response pageTwoResponse = http.get(origin + "/ai-duanju/2/", origin + "/");
        require(pageTwoResponse.status == 200, "live page two HTTP " + pageTwoResponse.status);
        Hub51Parser.CategoryPage pageTwo = Hub51Parser.parseCategory(pageTwoResponse.body, origin, 2);
        System.out.println("live page two: raw=" + pageTwo.rawCount + " visible=" + pageTwo.items.size());

        Hub51Http.Response searchResponse = http.get(
                origin + "/search/video/" + java.net.URLEncoder.encode("系统", "UTF-8") + "/",
                origin + "/"
        );
        require(searchResponse.status == 200, "live search HTTP " + searchResponse.status);
        Hub51Parser.CategoryPage search = Hub51Parser.parseSearch(searchResponse.body, origin, 1);
        System.out.println("live search: raw=" + search.rawCount + " visible=" + search.items.size()
                + " pages=" + search.pageCount);

        Hub51Http.Response detailResponse = http.get(
                origin + "/video/" + videoId + "/", origin + "/"
        );
        require(detailResponse.status == 200, "live detail HTTP " + detailResponse.status);
        Hub51Parser.Detail detail = Hub51Parser.parseDetail(detailResponse.body, origin);
        System.out.println("live detail: episodes=" + detail.episodes.size()
                + " titleLength=" + detail.video.title.length());

        Hub51Http.Response playResponse = http.get(
                origin + "/api/videos/" + videoId + "/play?ep=1&page_texts=0",
                origin + "/video/" + videoId + "/"
        );
        require(playResponse.status == 200, "live play HTTP " + playResponse.status);
        URL playUrl = new URL(Hub51Parser.parsePlay(playResponse.body));
        System.out.println("live play: host=" + playUrl.getHost() + " protocol=" + playUrl.getProtocol());
    }

    private static String readFile(String path) throws Exception {
        InputStream input = new FileInputStream(path);
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        byte[] buffer = new byte[8192];
        int count;
        while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
        input.close();
        return new String(output.toByteArray(), StandardCharsets.UTF_8);
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
}
