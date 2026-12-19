package com.tvsource.beer;

import java.util.LinkedHashSet;
import java.util.Set;

public final class BeerParserTest {
    private BeerParserTest() {
    }

    public static void main(String[] args) throws Exception {
        String category = "<html><article>"
                + "<meta itemprop=\"url mainEntityOfPage\" content=\"/archives/101/\">"
                + "<a href=\"/archives/101/\"><div class=\"post-card\" "
                + "x-bg-loader-url=\"https://pic.example.com/101.jpg\">"
                + "<h2 class=\"post-card-title\">测试短剧 第1集</h2>"
                + "<span class=\"post-card-tag\">AI成人短剧</span>"
                + "<a href=\"/category/cbdj/\">AI成人短剧</a>"
                + "</div></a></article>"
                + "<article><a href=\"/archives/202/\"><div class=\"post-card\">"
                + "<h2 class=\"post-card-title\">排除内容</h2>"
                + "<a href=\"/category/xsxy/\">学生校园</a>"
                + "<a href=\"/category/cbdj/\">AI成人短剧</a>"
                + "</div></a></article>"
                + "<div class=\"page-jump\"><span class=\"page-info\"> 1/64 </span></div>"
                + "</html>";
        BeerParser.CategoryPage page = BeerParser.parseCategory(
                category, "https://beer.example", 1, "AI成人短剧"
        );
        require(page.rawCount == 2, "two raw cards expected");
        require(page.items.size() == 1, "denied card should be removed");
        require(page.items.get(0).id.equals("101"), "allowed ID expected");
        require(page.items.get(0).title.equals("测试短剧 第1集"), "title expected");
        require(page.items.get(0).picture.equals("https://pic.example.com/101.jpg"), "cover expected");
        require(page.pageCount == 64, "page count expected");

        String detail = "<html><meta itemprop=\"image\" content=\"/cover.jpg\">"
                + "<h1 class=\"post-title\">测试短剧 第1集</h1>"
                + "<ul class=\"post-meta\"><li>"
                + "<a href=\"/category/wpcz/\">今日吃瓜</a>"
                + "<a href=\"/category/cbdj/\">AI成人短剧</a>"
                + "</li></ul>"
                + "<div class=\"dplayer\" data-video_id=\"101001\" "
                + "data-video_type_name=\"AI成人短剧\" "
                + "data-config='{\"video\":{\"url\":\"https://cdn.example.com/a.m3u8?auth=1\"}}'>"
                + "</div>"
                + "<div class=\"dplayer\" data-video_id=\"101002\" "
                + "data-video_type_name=\"AI成人短剧\" "
                + "data-config='{\"video\":{\"url\":\"https://cdn.example.com/b.m3u8?auth=2\"}}'>"
                + "</div></html>";
        BeerParser.Detail parsed = BeerParser.parseDetail(
                detail, "https://beer.example", "101", allowedCategories()
        );
        require(parsed.video.id.equals("101"), "detail ID expected");
        require(parsed.video.picture.equals("https://beer.example/cover.jpg"), "relative image expected");
        require(parsed.episodes.size() == 2 && parsed.episodes.last() == 2, "two episodes expected");
        require(parsed.playUrl(2).contains("auth=2"), "second play URL expected");

        boolean denied = false;
        try {
            BeerParser.parseDetail(
                    detail.replace("测试短剧", "学生短剧"),
                    "https://beer.example", "101", allowedCategories()
            );
        } catch (IllegalArgumentException error) {
            denied = true;
        }
        require(denied, "denied detail title should be rejected");

        boolean wrongCategory = false;
        try {
            BeerParser.parseDetail(
                    detail.replace("AI成人短剧</a>", "探花精选</a>"),
                    "https://beer.example", "101", allowedCategories()
            );
        } catch (IllegalArgumentException error) {
            wrongCategory = true;
        }
        require(wrongCategory, "denied detail category should be rejected");
        System.out.println("BeerParserTest OK");
    }

    private static Set<String> allowedCategories() {
        Set<String> categories = new LinkedHashSet<>();
        categories.add("AI成人短剧");
        categories.add("51原创短剧");
        categories.add("成人视频");
        categories.add("精品动漫");
        categories.add("51原创");
        categories.add("骚男骚女");
        categories.add("擦边撩骚");
        categories.add("性爱技巧");
        categories.add("每日大赛");
        return categories;
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }
}
