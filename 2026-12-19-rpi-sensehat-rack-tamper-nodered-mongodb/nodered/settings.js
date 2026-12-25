const fs = require("fs");

const adminUser = process.env.NODERED_ADMIN_USER || "admin";
const adminPassHash = process.env.NODERED_ADMIN_PASS_HASH;

module.exports = {
  flowFile: "flows.json",
  flowFilePretty: true,
  credentialSecret: process.env.NODERED_CREDENTIAL_SECRET || "change-me-in-env",
  uiPort: process.env.PORT || 1880,
  diagnostics: { enabled: true, ui: true },
  logging: {
    console: { level: "info", metrics: false, audit: false }
  },
  editorTheme: {
    projects: { enabled: false }
  },
  adminAuth: adminPassHash
    ? {
        type: "credentials",
        users: [
          {
            username: adminUser,
            password: adminPassHash,
            permissions: "*"
          }
        ]
      }
    : undefined,
  functionExternalModules: false,
  functionGlobalContext: {
    crypto: require("crypto"),
    mongodb: require("mongodb"),
    fs: fs
  }
};
