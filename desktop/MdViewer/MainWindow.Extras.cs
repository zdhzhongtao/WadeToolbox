using System;
using System.Windows;
using System.Windows.Controls;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 第二批次：自动滚动、幻灯片演示。页面状态由 app.js 负责，宿主只做菜单/快捷键与 Zen 模式协同。
    /// </summary>
    public partial class MainWindow
    {
        // ───────────────────────── 自动滚动 ─────────────────────────

        private int _autoScrollSpeed;

        private void SetAutoScrollSpeed(int speed)
        {
            if (speed < 0 || speed > 3) speed = 0;
            if (!_session.HasDocument && speed > 0)
            {
                StatusRight.Text = "先打开一篇文档再自动滚动";
                UpdateAutoScrollMenu();
                return;
            }

            _autoScrollSpeed = speed;
            UpdateAutoScrollMenu();
            PostToPage("autoScroll", speed.ToString());
            StatusRight.Text = speed == 0
                ? "自动滚动：已停止"
                : "自动滚动：" + speed + "x，滚轮/按键即可停止";
        }

        private void UpdateAutoScrollMenu()
        {
            if (AutoScrollOffMenuItem == null) return;
            AutoScrollOffMenuItem.IsChecked = _autoScrollSpeed == 0;
            if (AutoScroll1MenuItem != null) AutoScroll1MenuItem.IsChecked = _autoScrollSpeed == 1;
            if (AutoScroll2MenuItem != null) AutoScroll2MenuItem.IsChecked = _autoScrollSpeed == 2;
            if (AutoScroll3MenuItem != null) AutoScroll3MenuItem.IsChecked = _autoScrollSpeed == 3;
        }

        /// <summary>页面因为滚到底或用户自己滚动而停下；只同步 UI，不再往页面发指令。</summary>
        private void ResetAutoScrollFromPage()
        {
            if (_autoScrollSpeed == 0) return;
            _autoScrollSpeed = 0;
            UpdateAutoScrollMenu();
            StatusRight.Text = "自动滚动：已停止";
        }

        // ───────────────────────── 幻灯片 ─────────────────────────

        private bool _slideshowActive;
        private bool _slideshowEnteredZen;

        private void ToggleSlideshow()
        {
            if (!_session.HasDocument)
            {
                StatusRight.Text = "先打开一篇文档再演示";
                return;
            }
            if (_currentMode != ModeRead)
            {
                StatusRight.Text = "幻灯片只在阅读模式演示，请先切回阅读";
                return;
            }
            if (!_webReady || !_web.IsReady)
            {
                StatusRight.Text = "页面还没准备好，暂时不能演示";
                return;
            }

            if (_slideshowActive)
            {
                PostToPage("slideshow", "stop");
                return;
            }

            _slideshowActive = true;
            _slideshowEnteredZen = !IsZenMode;
            if (_slideshowEnteredZen) ToggleZenMode();
            UpdateBreadcrumb();
            PostToPage("slideshow", "start");
        }

        private void OnSlideshowClosed()
        {
            _slideshowActive = false;
            if (_slideshowEnteredZen && IsZenMode) ToggleZenMode();
            _slideshowEnteredZen = false;
            UpdateBreadcrumb();
            StatusRight.Text = "幻灯片演示已结束";
        }

        /// <summary>换文档/重渲染时页面会重建，放映状态要跟着收掉，别让 Zen 模式一直挂着。</summary>
        private void StopSlideshowForNavigation()
        {
            if (!_slideshowActive) return;
            _slideshowActive = false;
            if (_slideshowEnteredZen && IsZenMode) ToggleZenMode();
            _slideshowEnteredZen = false;
        }
    }
}
