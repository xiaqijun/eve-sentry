<script>
export default {}
</script>

<style>
page {
    min-height: 100%;
    background-color: #0e1820;
    color: #f1f5fa;
}

/* #ifdef H5 */
/* This single-page client does not use uni-app's CDN-backed transition shadow. */
body::after {
    animation: none !important;
}
/* #endif */
</style>
