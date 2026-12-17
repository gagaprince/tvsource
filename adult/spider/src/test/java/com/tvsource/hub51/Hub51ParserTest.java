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
        } else if (args.length >= 1 && "--huangtao-live".equals(args[0])) {
            huangtaoLiveTests(args.length > 1 ? args[1] : "40289");
        } else if (args.length >= 1 && "--crd91-live".equals(args[0])) {
            crd91LiveTests(args.length > 1 ? args[1] : "15610");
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

        String huangtaoCategory = "<html><section><article class=\"drama-card\">"
                + "<a href=\"/drama/300/\" data-track-item-id=\"300\" "
                + "data-track-item-name=\"黄桃正常短剧\">"
                + "<img data-src=\"https://pic.hfdqcn.cn/300.jpg\"></a>"
                + "<span class=\"eps-flag\">更新中 · 4集</span><h3>黄桃正常短剧</h3>"
                + "</article><article class=\"drama-card\">"
                + "<a data-track-item-id=\"400\" data-track-item-name=\"排除短剧\"></a>"
                + "<p>乱伦题材</p></article></section>"
                + "<div data-page-jump data-page=\"1\" data-pages=\"78\"></div></html>";
        Hub51Parser.CategoryPage huangtaoPage = Hub51Parser.parseCategory(
                huangtaoCategory, "https://huangtao.example", 1
        );
        require(huangtaoPage.rawCount == 2, "two HuangTao cards expected");
        require(huangtaoPage.items.size() == 1, "HuangTao denied card should be removed");
        require(huangtaoPage.items.get(0).id.equals("300"), "HuangTao ID expected");
        require(huangtaoPage.items.get(0).title.equals("黄桃正常短剧"), "HuangTao title expected");
        require(huangtaoPage.items.get(0).remarks.equals("更新中·4集"), "HuangTao remarks expected");
        require(huangtaoPage.pageCount == 78, "HuangTao pager expected");

        String huangtaoDetail = "<script id=\"ninePlayData\" type=\"application/json\">"
                + "{\"id\":\"300\",\"title\":\"黄桃正常短剧\","
                + "\"poster\":\"https://pic.hfdqcn.cn/300.jpg\","
                + "\"description\":\"公开简介\",\"epTotal\":2,"
                + "\"eps\":[{\"n\":1,\"meta\":\"2026-12-18 上线\"},{\"n\":2}],"
                + "\"tracking\":{\"drama_tag_name\":\"都市,爱情\","
                + "\"drama_type_name\":\"AI短剧\"}}</script>";
        Hub51Parser.Detail huangtaoParsed = Hub51Parser.parseHuangTaoDetail(
                huangtaoDetail, "https://huangtao.example"
        );
        require(huangtaoParsed.video.id.equals("300"), "HuangTao detail ID expected");
        require(huangtaoParsed.video.year.equals("2026"), "HuangTao year expected");
        require(huangtaoParsed.typeName.equals("AI短剧"), "HuangTao category expected");
        require(huangtaoParsed.episodes.size() == 2, "HuangTao episodes expected");
        String huangtaoPlay = "{\"status\":1,\"data\":{\"src\":"
                + "\"https://cdn.example.com/huangtao.m3u8?auth_key=test\"}}";
        require(
                Hub51Parser.parseHuangTaoPlay(huangtaoPlay).contains("huangtao.m3u8"),
                "HuangTao play URL expected"
        );

        String crd91Category = "<html><div class=\"grid\">"
                + "<a class=\"card\" href=\"/duanju/301-good/\" data-track-item-id=\"301\" "
                + "data-track-item-type=\"video\" data-track-item-name=\"91正常短剧\">"
                + "<img data-src=\"https://pic.hfdqcn.cn/301.jpg\">"
                + "<span class=\"eps-flag\">更新中 · 3集</span></a>"
                + "<a class=\"card\" href=\"/duanju/302-bad/\" data-track-item-id=\"302\" "
                + "data-track-item-type=\"video\" data-track-item-name=\"排除短剧\">"
                + "<p>乱伦题材</p></a>"
                + "<a class=\"card\" href=\"/xiaoshuo/303/\" data-track-item-id=\"303\" "
                + "data-track-item-type=\"novel\" data-track-item-name=\"小说结果\"></a>"
                + "</div><nav data-pages=\"73\"></nav></html>";
        Hub51Parser.CategoryPage crd91Page = Hub51Parser.parseCrd91Category(
                crd91Category, "https://91crdjai.com", 1, "duanju"
        );
        require(crd91Page.rawCount == 2, "two 91CRD video cards expected");
        require(crd91Page.items.size() == 1, "91CRD denied card should be removed");
        require(crd91Page.items.get(0).id.equals("duanju__301"), "91CRD composite ID expected");
        require(crd91Page.items.get(0).title.equals("91正常短剧"), "91CRD title expected");
        require(crd91Page.items.get(0).remarks.equals("更新中·3集"), "91CRD remarks expected");
        require(crd91Page.pageCount == 73, "91CRD pager expected");

        String crd91Search = crd91Category.replace(
                "</div><nav",
                "<a class=\"card\" href=\"/zhenrenju/304-good/\" "
                + "data-track-item-id=\"304\" data-track-item-type=\"video\" "
                + "data-track-item-name=\"真人结果\"></a></div><nav"
        );
        Hub51Parser.CategoryPage search = Hub51Parser.parseCrd91Search(
                crd91Search, "https://91crdjai.com", 1
        );
        require(search.items.size() == 2, "91CRD search should keep only allowed videos");

        String crd91Detail = "<script id=\"playInitialData\" type=\"application/json\">"
                + "{\"id\":\"301\",\"title\":\"91正常短剧\","
                + "\"poster\":\"https://pic.hfdqcn.cn/301.jpg\","
                + "\"description\":\"公开简介\","
                + "\"eps\":[{\"n\":1},{\"n\":2}],"
                + "\"tracking\":{\"drama_tag_name\":\"都市,爱情\","
                + "\"drama_type_name\":\"成人短剧\"}}</script>";
        Hub51Parser.Detail crd91Parsed = Hub51Parser.parseCrd91Detail(
                crd91Detail, "https://91crdjai.com", "duanju__301"
        );
        require(crd91Parsed.video.id.equals("duanju__301"), "91CRD detail ID expected");
        require(crd91Parsed.typeName.equals("成人短剧"), "91CRD category expected");
        require(crd91Parsed.episodes.size() == 2, "91CRD episodes expected");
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

    private static void huangtaoLiveTests(String videoId) throws Exception {
        Hub51Http http = new Hub51Http();
        String origin = "https://a0de7.sezbfidww.cc";
        Hub51Http.Response categoryResponse = http.get(origin + "/ai-duanju/", origin + "/");
        require(categoryResponse.status == 200, "HuangTao category HTTP " + categoryResponse.status);
        Hub51Parser.CategoryPage page = Hub51Parser.parseCategory(categoryResponse.body, origin, 1);
        System.out.println("huangtao category: raw=" + page.rawCount + " visible=" + page.items.size()
                + " pages=" + page.pageCount);
        require(page.items.size() > 0, "HuangTao visible cards expected");

        Hub51Http.Response searchResponse = http.get(
                origin + "/search/video/" + java.net.URLEncoder.encode("剑道", "UTF-8") + "/",
                origin + "/"
        );
        require(searchResponse.status == 200, "HuangTao search HTTP " + searchResponse.status);
        Hub51Parser.CategoryPage search = Hub51Parser.parseSearch(searchResponse.body, origin, 1);
        System.out.println("huangtao search: raw=" + search.rawCount + " visible=" + search.items.size()
                + " pages=" + search.pageCount);
        require(search.items.size() > 0, "HuangTao search results expected");

        Hub51Http.Response detailResponse = http.get(
                origin + "/video/" + videoId + "/", origin + "/"
        );
        require(detailResponse.status == 200, "HuangTao detail HTTP " + detailResponse.status);
        Hub51Parser.Detail detail = Hub51Parser.parseHuangTaoDetail(detailResponse.body, origin);
        System.out.println("huangtao detail: episodes=" + detail.episodes.size()
                + " titleLength=" + detail.video.title.length());
        require(!detail.episodes.isEmpty(), "HuangTao episodes expected");
    }

    private static void crd91LiveTests(String videoId) throws Exception {
        Hub51Http http = new Hub51Http();
        String origin = "https://91crdjai.com";
        Hub51Http.Response categoryResponse = http.get(origin + "/duanju/", origin + "/");
        require(categoryResponse.status == 200, "91CRD category HTTP " + categoryResponse.status);
        Hub51Parser.CategoryPage page = Hub51Parser.parseCrd91Category(
                categoryResponse.body, origin, 1, "duanju"
        );
        System.out.println("91crd category: raw=" + page.rawCount + " visible=" + page.items.size()
                + " pages=" + page.pageCount);
        require(page.items.size() > 0, "91CRD visible cards expected");

        Hub51Http.Response searchResponse = http.get(
                origin + "/search/" + java.net.URLEncoder.encode("总裁", "UTF-8") + "/",
                origin + "/"
        );
        require(searchResponse.status == 200, "91CRD search HTTP " + searchResponse.status);
        Hub51Parser.CategoryPage search = Hub51Parser.parseCrd91Search(
                searchResponse.body, origin, 1
        );
        System.out.println("91crd search: raw=" + search.rawCount + " visible=" + search.items.size()
                + " pages=" + search.pageCount);
        require(search.items.size() > 0, "91CRD search results expected");

        Hub51Http.Response detailResponse = http.get(
                origin + "/duanju/" + videoId + "/1/", origin + "/"
        );
        require(detailResponse.status == 200, "91CRD detail HTTP " + detailResponse.status);
        Hub51Parser.Detail detail = Hub51Parser.parseCrd91Detail(
                detailResponse.body, origin, "duanju__" + videoId
        );
        System.out.println("91crd detail: episodes=" + detail.episodes.size()
                + " titleLength=" + detail.video.title.length());
        require(!detail.episodes.isEmpty(), "91CRD episodes expected");
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
}
