export default {
  fetch(request) {
    const url = new URL(request.url);
    return Response.redirect(`https://do.orty.md${url.pathname}${url.search}`, 301);
  },
};
