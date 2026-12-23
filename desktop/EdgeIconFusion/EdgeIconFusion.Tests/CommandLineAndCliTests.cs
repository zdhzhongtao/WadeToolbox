using System;
using System.IO;
using System.Text;
using EdgeIconFusion.Core;
using SkiaSharp;

namespace EdgeIconFusion.Tests
{
    public class CommandLineAndCliTests
    {
        [Fact]
        public void Parse_SupportsSpaceAndEqualsForms()
        {
            CommandLineOptions o = CommandLineOptions.Parse(new[]
            {
                "--input", "a.png", "--output=out.ico", "--profile", "Profile 1",
                "--scale", "65", "--no-plate", "--no-trim", "--project-name=Miele", "--user-data-dir", @"C:\Temp\UD"
            });

            Assert.Equal("a.png", o.InputPath);
            Assert.Equal("out.ico", o.OutputPath);
            Assert.Equal("Profile 1", o.ProfileDirectory);
            Assert.Equal("Miele", o.ProjectName);
            Assert.Equal(@"C:\Temp\UD", o.UserDataDir);
            Assert.Equal(0.65, o.BadgeScale, 3);
            Assert.False(o.UsePlate);
            Assert.False(o.TrimTransparent);
            Assert.True(o.IsHeadless);
            Assert.False(o.Apply);
        }

        [Fact]
        public void Parse_PositionalInput_AndApplyMode()
        {
            CommandLineOptions o = CommandLineOptions.Parse(new[] { "icon.svg", "--profile", "Default", "--apply", "--overwrite-picture" });
            Assert.Equal("icon.svg", o.InputPath);
            Assert.True(o.Apply);
            Assert.True(o.OverwriteProfilePicturePng);
            Assert.True(o.IsHeadless);
        }

        [Fact]
        public void Parse_ProfileOnly_IsNotHeadless()
        {
            CommandLineOptions o = CommandLineOptions.Parse(new[] { "--profile", "Profile 1" });
            Assert.False(o.IsHeadless);
            Assert.Equal("Profile 1", o.ProfileDirectory);
        }

        [Fact]
        public void CliRunner_GeneratesIcoHeadless()
        {
            string dir = TestImages.MakeTempDir("eif-cli");
            try
            {
                string input = Path.Combine(dir, "icon.png");
                string output = Path.Combine(dir, "out", "Edge Profile.ico");
                File.WriteAllBytes(input, TestImages.MakeSolidPng(64, SKColors.Red));

                CommandLineOptions o = CommandLineOptions.Parse(new[] { "--input", input, "--output", output, "--scale", "50" });
                CliRunResult res = CliRunner.Run(o, dir, Path.Combine(dir, "backups"));

                Assert.Equal(0, res.ExitCode);
                Assert.True(File.Exists(output));
                byte[] ico = File.ReadAllBytes(output);
                Assert.Equal(1, ico[2]);
                Assert.Equal(8, ico[4] | (ico[5] << 8));
                Assert.Contains("已生成 ICO", res.Message);
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void CliRunner_AppliesToProfileInCustomUserData()
        {
            string dir = TestImages.MakeTempDir("eif-cli");
            try
            {
                string userData = Path.Combine(dir, "User Data");
                string profileDir = Path.Combine(userData, "Profile 1");
                Directory.CreateDirectory(profileDir);
                File.WriteAllText(Path.Combine(userData, "Local State"),
                    "{\"profile\":{\"info_cache\":{\"Profile 1\":{\"name\":\"Miele\"}}}}", Encoding.UTF8);
                string target = Path.Combine(profileDir, EdgeProfileService.IconFileName);
                File.WriteAllBytes(target, Encoding.UTF8.GetBytes("ORIGINAL"));
                string input = Path.Combine(dir, "logo.png");
                File.WriteAllBytes(input, TestImages.MakeSolidPng(48, SKColors.Green));
                string backupRoot = Path.Combine(dir, "backups");

                CommandLineOptions o = CommandLineOptions.Parse(new[]
                {
                    "--input", input, "--profile", "Profile 1", "--apply", "--user-data-dir", userData
                });
                CliRunResult res = CliRunner.Run(o, null, backupRoot);

                Assert.Equal(0, res.ExitCode);
                Assert.NotEqual(Encoding.UTF8.GetBytes("ORIGINAL"), File.ReadAllBytes(target));
                Assert.Equal(Encoding.UTF8.GetBytes("ORIGINAL"), File.ReadAllBytes(Path.Combine(backupRoot, "Profile 1", EdgeProfileService.OriginalBackupFileName)));
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void CliRunner_ListsProfiles()
        {
            string dir = TestImages.MakeTempDir("eif-cli");
            try
            {
                string userData = Path.Combine(dir, "User Data");
                Directory.CreateDirectory(Path.Combine(userData, "Default"));
                File.WriteAllText(Path.Combine(userData, "Local State"),
                    "{\"profile\":{\"info_cache\":{\"Default\":{\"name\":\"Work\"}}}}", Encoding.UTF8);
                CommandLineOptions o = CommandLineOptions.Parse(new[] { "--list-profiles", "--user-data-dir", userData });
                CliRunResult res = CliRunner.Run(o);
                Assert.Equal(0, res.ExitCode);
                Assert.Contains("Default\tWork", res.Message);
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }

        [Fact]
        public void CliRunner_InvalidInput_ReturnsNonZero()
        {
            CommandLineOptions o = CommandLineOptions.Parse(new[] { "--input", Path.Combine(Path.GetTempPath(), "eif-nope-" + Guid.NewGuid().ToString("N") + ".png"), "--output", "x.ico" });
            CliRunResult res = CliRunner.Run(o);
            Assert.Equal(1, res.ExitCode);
            Assert.Contains("找不到", res.Message);
        }

        [Fact]
        public void CliRunner_NoHeadlessArgs_ReturnsUsageHint()
        {
            CliRunResult res = CliRunner.Run(new CommandLineOptions());
            Assert.Equal(1, res.ExitCode);
            Assert.Contains("--input", res.Message);
        }

        [Fact]
        public void Parse_ApplyOrOutputWithoutInput_EntersHeadlessAndFailsGracefully()
        {
            CommandLineOptions applyOnly = CommandLineOptions.Parse(new[] { "--profile", "Default", "--apply" });
            Assert.True(applyOnly.IsHeadless);
            CliRunResult r1 = CliRunner.Run(applyOnly);
            Assert.Equal(1, r1.ExitCode);

            CommandLineOptions outputOnly = CommandLineOptions.Parse(new[] { "--output", "out.ico" });
            Assert.True(outputOnly.IsHeadless);
            CliRunResult r2 = CliRunner.Run(outputOnly);
            Assert.Equal(1, r2.ExitCode);
        }
    }
}
