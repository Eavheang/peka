import { defineConfig } from "vitepress";
import { withMermaid } from "vitepress-plugin-mermaid";

// docs/ stays plain Markdown that also reads on GitHub; this only adds the site around it.
export default withMermaid(
  defineConfig({
    title: "PEKA Docs",
    description: "Private Enterprise Knowledge Assistant: self-hosted RAG with cited answers",
    base: "/peka/",
    // The root README is the home page; sub-folder READMEs keep their /<dir>/README route so links work on GitHub too.
    rewrites: { "README.md": "index.md" },
    srcExclude: ["node_modules/**"],
    cleanUrls: true,
    // Pages link to the running app (localhost:3000, :8000/docs); every other dead link fails the build.
    ignoreDeadLinks: "localhostLinks",
    markdown: { languageAlias: { env: "dotenv" } },
    lastUpdated: true,
    themeConfig: {
      nav: [
        { text: "Get started", link: "/getting-started" },
        { text: "API", link: "/service/api-reference" },
        { text: "GitHub", link: "https://github.com/Eavheang/peka" },
      ],
      sidebar: [
        {
          text: "Understand PEKA",
          items: [
            { text: "Overview", link: "/" },
            { text: "What is PEKA?", link: "/what-is-peka" },
            { text: "How it works", link: "/how-it-works" },
            { text: "User guide", link: "/user-guide" },
          ],
        },
        {
          text: "Run it",
          items: [
            { text: "Getting started", link: "/getting-started" },
            { text: "System requirements", link: "/system-requirements" },
            { text: "Config & Docker", link: "/config/README" },
            { text: "Security & roles", link: "/security" },
            { text: "Backup and restore", link: "/backup-and-restore" },
          ],
        },
        {
          text: "Architecture",
          items: [
            { text: "Overview", link: "/architecture/overview" },
            { text: "Indexing", link: "/architecture/indexing" },
            { text: "Chat & RAG", link: "/architecture/chat-and-rag" },
            { text: "Key flows", link: "/architecture/flows" },
          ],
        },
        {
          text: "Reference",
          items: [
            { text: "Service (backend)", link: "/service/README" },
            { text: "API reference", link: "/service/api-reference" },
            { text: "Data model", link: "/service/data-model" },
            { text: "Web client", link: "/webclient/README" },
          ],
        },
        {
          text: "Project",
          items: [
            { text: "Development & CI", link: "/development" },
            { text: "Answer-quality evaluation", link: "/evaluation" },
            { text: "Glossary & troubleshooting", link: "/glossary-and-troubleshooting" },
          ],
        },
      ],
      search: { provider: "local" },
      outline: [2, 3],
      editLink: {
        pattern: "https://github.com/Eavheang/peka/edit/main/docs/:path",
        text: "Edit this page on GitHub",
      },
      socialLinks: [{ icon: "github", link: "https://github.com/Eavheang/peka" }],
      footer: { message: "Released under the MIT License." },
    },
  }),
);
